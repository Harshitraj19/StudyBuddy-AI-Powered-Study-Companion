from flask import Flask, render_template, request, jsonify
import os
import io
import json
import math
import datetime

# === Third-Party API Imports ===
from serpapi import GoogleSearch
from google import genai
from google.genai.errors import APIError

# === HELPER MODULE IMPORTS ===
from pdf_extraction import process_pdf
from routine_planner import generate_routine as plan_routine

app = Flask(__name__)

# =================== 🔑 CONFIGURATION & API KEYS ===================
SERPAPI_API_KEY = "cdfa6aec5236dc9aa501beadfb0fbf3e2211ed645097d52b4de20f0d744b6a7a"
GEMINI_API_KEY = "AIzaSyA9hfwshdlwHY0NBvhbFQirvKKhM3dMWic"

UPLOAD_FOLDER = 'uploads'
if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

# Initialize Gemini Client ONCE
client = None
if GEMINI_API_KEY and not GEMINI_API_KEY.startswith("YOUR_"):
    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
    except Exception as e:
        print(f"ERROR: Gemini client initialization failed: {e}")
# =================================================================

# =================== 📁 DATABASE FILES ===================
DB_FILE = 'progress_db.json'
TIMETABLE_FILE = 'timetable.json'


def load_progress_data():
    try:
        with open(DB_FILE, 'r') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {
            "user_id_1": {
                "study_time": "0h 0m",
                "documents": 0,
                "questions": 0,
                "streak": "0 days"
            }
        }


def save_progress_data(data):
    with open(DB_FILE, 'w') as f:
        json.dump(data, f, indent=4)


def load_timetable():
    try:
        with open(TIMETABLE_FILE, 'r') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_timetable_data(data):
    with open(TIMETABLE_FILE, 'w') as f:
        json.dump(data, f, indent=4)


# =================== 🏠 BASE ROUTE ===================
@app.route('/')
def home():
    return render_template('index.html')


# =================== 📊 PROGRESS ROUTES ===================
@app.route('/get_progress', methods=['GET'])
def get_progress():
    current_user_id = "user_id_1"
    db_data = load_progress_data()
    progress_data = db_data.get(current_user_id, {})
    return jsonify(progress_data)


@app.route('/record_question', methods=['POST'])
def record_question():
    current_user_id = "user_id_1"
    db_data = load_progress_data()
    user_data = db_data.get(current_user_id)
    if user_data:
        try:
            user_data['questions'] = user_data.get('questions', 0) + 1
        except (ValueError, TypeError):
            user_data['questions'] = 1
        save_progress_data(db_data)
        return jsonify({"message": "Question count updated."}), 200
    return jsonify({"error": "User data not found."}), 404


@app.route('/record_document', methods=['POST'])
def record_document():
    current_user_id = "user_id_1"
    db_data = load_progress_data()
    user_data = db_data.get(current_user_id)
    if user_data:
        user_data['documents'] = user_data.get('documents', 0) + 1
        save_progress_data(db_data)
        return jsonify({"message": "Document count updated."}), 200
    return jsonify({"error": "User data not found."}), 404


# =================== 💬 GENERAL CHAT ROUTE ===================
@app.route('/chat', methods=['POST'])
def chat():
    data = request.get_json()
    user_question = data.get('question', '')

    if not user_question:
        return jsonify({'response': 'No question received!'}), 400

    # Try Gemini first for a better AI response
    if client:
        try:
            prompt = f"You are a helpful study assistant. Answer this student's question clearly and educationally:\n\n{user_question}"
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=prompt
            )
            return jsonify({'response': response.text})
        except Exception:
            pass

    # Fallback to SerpAPI
    try:
        params = {
            "engine": "google",
            "q": user_question,
            "api_key": SERPAPI_API_KEY,
        }
        search = GoogleSearch(params)
        results = search.get_dict()
        if "answer_box" in results:
            response_text = results["answer_box"].get("answer", "Sorry, I couldn't find a direct answer.")
        else:
            organic_results = results.get("organic_results", [])
            response_text = organic_results[0].get("snippet", "Sorry, I couldn't find an answer.") if organic_results else "Sorry, I couldn't find an answer."
        return jsonify({'response': response_text})
    except Exception as e:
        return jsonify({'response': f"An error occurred: {str(e)}"}), 500


# =================== 📄 PDF CHAT ROUTE (Context-Aware) ===================
@app.route('/chat_with_pdf', methods=['POST'])
def chat_with_pdf():
    """Answers questions about the uploaded PDF using Gemini with document context."""
    data = request.get_json()
    user_question = data.get('question', '')
    pdf_context = data.get('context', '')

    if not user_question:
        return jsonify({'response': 'No question received!'}), 400

    if not pdf_context:
        return jsonify({'response': 'No PDF content available. Please upload and extract a PDF first.'}), 400

    if not client:
        return jsonify({'response': 'AI service not initialized. Check GEMINI_API_KEY.'}), 503

    # Truncate context to avoid token limits (keep ~8000 chars)
    truncated_context = pdf_context[:8000] if len(pdf_context) > 8000 else pdf_context

    prompt = f"""You are a knowledgeable study assistant. A student has uploaded a PDF document and wants to ask questions about it.
Use ONLY the following document content to answer the student's question. If the answer cannot be found in the document, say so clearly.

DOCUMENT CONTENT:
{truncated_context}

STUDENT QUESTION:
{user_question}

Provide a clear, concise, educational answer based on the document content."""

    try:
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt
        )
        # Update question count
        record_question()
        return jsonify({'response': response.text})
    except APIError as e:
        return jsonify({'response': f"AI error: {e.message}"}), 500
    except Exception as e:
        return jsonify({'response': f"Unexpected error: {str(e)}"}), 500


# =================== ⬆️ PDF UPLOAD ROUTE ===================
@app.route('/upload_pdf', methods=['POST'])
def upload_pdf():
    if 'file' not in request.files:
        return jsonify({'message': 'No file uploaded!'}), 400

    file = request.files['file']
    if file.filename == '':
        return jsonify({'message': 'No selected file'}), 400

    if file:
        filename = file.filename
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        try:
            file.save(filepath)
            # Update document count
            current_user_id = "user_id_1"
            db_data = load_progress_data()
            user_data = db_data.get(current_user_id, {})
            user_data['documents'] = user_data.get('documents', 0) + 1
            db_data[current_user_id] = user_data
            save_progress_data(db_data)
            return jsonify({
                'message': f'PDF "{filename}" uploaded successfully!',
                'filename': filename
            })
        except Exception as e:
            return jsonify({'message': f'File save failed: {str(e)}'}), 500


# =================== 📝 EXTRACT TEXT ROUTE ===================
@app.route('/extract_text', methods=['POST'])
def extract_text():
    if 'file' not in request.files:
        return jsonify({'error': 'No file uploaded'}), 400

    file = request.files['file']
    try:
        file_stream = io.BytesIO(file.read())
        text = process_pdf(file_stream)
        return jsonify({'text': text})
    except Exception as e:
        return jsonify({'error': f'PDF extraction error: {str(e)}'}), 500


# =================== 📅 TIMETABLE ROUTES ===================
@app.route('/get_timetable', methods=['GET'])
def get_timetable():
    """Returns the saved weekly timetable."""
    timetable = load_timetable()
    return jsonify(timetable)


@app.route('/save_timetable', methods=['POST'])
def save_timetable():
    """Saves the weekly timetable from the frontend."""
    data = request.get_json()
    if not data:
        return jsonify({'message': 'No timetable data received'}), 400
    try:
        save_timetable_data(data)
        return jsonify({'message': 'Timetable saved successfully!'})
    except Exception as e:
        return jsonify({'message': f'Failed to save timetable: {str(e)}'}), 500


# =================== 🔔 SMART RECOMMENDATION ROUTE ===================
@app.route('/get_recommendation', methods=['GET'])
def get_recommendation():
    """Returns the next recommended subject based on current time and timetable."""
    timetable = load_timetable()

    if not timetable:
        return jsonify({'recommendation': None, 'message': 'No timetable found. Please create one first!'})

    now = datetime.datetime.now()
    day_name = now.strftime("%A")  # e.g. "Monday"
    current_time = now.strftime("%H:%M")

    day_schedule = timetable.get(day_name, {})

    if not day_schedule:
        # Find next day that has subjects
        for i in range(1, 7):
            next_day = (now + datetime.timedelta(days=i)).strftime("%A")
            if timetable.get(next_day):
                slots = sorted(timetable[next_day].items())
                subject = slots[0][1]
                time_slot = slots[0][0]
                return jsonify({
                    'recommendation': subject,
                    'day': next_day,
                    'time': time_slot,
                    'message': f'Nothing scheduled today. Next up: {subject} on {next_day} at {time_slot}'
                })
        return jsonify({'recommendation': None, 'message': 'No upcoming subjects found in your timetable.'})

    # Sort time slots for today
    sorted_slots = sorted(day_schedule.items())

    # Find next upcoming slot
    next_subject = None
    next_time = None
    for time_slot, subject in sorted_slots:
        if time_slot >= current_time:
            next_subject = subject
            next_time = time_slot
            break

    if next_subject:
        # Calculate time remaining
        slot_dt = datetime.datetime.strptime(next_time, "%H:%M").replace(
            year=now.year, month=now.month, day=now.day
        )
        diff = slot_dt - now
        minutes_left = int(diff.total_seconds() / 60)
        if minutes_left < 60:
            time_str = f"in {minutes_left} min"
        else:
            hours = minutes_left // 60
            mins = minutes_left % 60
            time_str = f"in {hours}h {mins}m"
        return jsonify({
            'recommendation': next_subject,
            'day': day_name,
            'time': next_time,
            'message': f'📚 Study {next_subject} today at {next_time} ({time_str})'
        })
    else:
        # All slots for today are past — find tomorrow or next upcoming
        for i in range(1, 7):
            next_day = (now + datetime.timedelta(days=i)).strftime("%A")
            if timetable.get(next_day):
                slots = sorted(timetable[next_day].items())
                subject = slots[0][1]
                time_slot = slots[0][0]
                return jsonify({
                    'recommendation': subject,
                    'day': next_day,
                    'time': time_slot,
                    'message': f"All done for today! Next: {subject} on {next_day} at {time_slot} 🎉"
                })

    return jsonify({'recommendation': None, 'message': 'Great job! No more sessions scheduled this week.'})


# =================== 📅 GENERATE STUDY PLAN ROUTE ===================
@app.route('/get_routine', methods=['POST'])
def get_routine():
    data = request.get_json()
    try:
        days_left = int(data.get('days_left', 0))
    except (TypeError, ValueError):
        return jsonify({'routine': [], 'error': 'Invalid number of days.'}), 400

    topics = data.get('topics', [])

    if days_left <= 0 or not topics:
        return jsonify({'routine': [], 'error': 'Provide valid days and topics.'}), 400

    routine_list = plan_routine(days_left, topics, include_dates=True)
    return jsonify({'routine': routine_list})


# =================== 📑 SUMMARIZE ROUTE ===================
@app.route('/summarize', methods=['POST'])
def summarize():
    data = request.get_json()
    text = data.get('text', '')

    if not text:
        return jsonify({'summary': 'No text provided!'}), 400

    if not client:
        return jsonify({'summary': 'AI service not initialized. Check GEMINI_API_KEY.'}), 503

    prompt = f"""Please provide a concise, factual summary of the following academic text. 
The summary must be 3 to 5 sentences long and accurately capture the key educational points.

TEXT: "{text}" """

    try:
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt
        )
        return jsonify({'summary': response.text})
    except APIError as e:
        return jsonify({'summary': f"AI Summarization failed: {e.message}"})
    except Exception as e:
        return jsonify({'summary': f"Unexpected error: {str(e)}"})


# =================== MAIN EXECUTION ===================
if __name__ == '__main__':
    app.run(debug=True)