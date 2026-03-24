import random
import re
from datetime import date
from models.db import get_db


MAX_MESSAGE_LEN = 300


def _normalize_text(message):
    text = (message or '').lower().strip()
    text = text[:MAX_MESSAGE_LEN]
    text = re.sub(r'[^a-z0-9\s]', ' ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def _detect_intent(text):
    if not text:
        return 'empty'

    greeting_tokens = {'hello', 'hi', 'hey', 'vanakkam', 'hai', 'helo'}
    words = set(text.split())
    if words & greeting_tokens or text in {'good morning', 'good evening', 'good afternoon'}:
        return 'greeting'

    if ('how many' in text or 'count' in text) and 'student' in text:
        return 'count_students'
    if ('how many' in text or 'count' in text) and 'staff' in text:
        return 'count_staff'
    if ('how many' in text or 'count' in text) and 'hod' in text:
        return 'count_hod'
    if 'today' in text and 'attendance' in text:
        return 'today_attendance'
    if 'what is this system' in text or ('what' in text and 'system' in text):
        return 'about_system'
    if 'how attendance works' in text or ('how' in text and 'attendance' in text and 'work' in text):
        return 'how_it_works'
    if 'who developed this system' in text or ('who' in text and 'develop' in text):
        return 'developer_info'
    if 'system error' in text or 'not working' in text:
        return 'system_error'
    if 'camera not working' in text or ('camera' in text and 'not' in text and 'work' in text):
        return 'camera_issue'
    if 'face not matching' in text or ('face' in text and ('mismatch' in text or 'match' in text)):
        return 'face_mismatch'

    return 'unknown'


def _safe_count(cursor, table_name):
    cursor.execute(f'SELECT COUNT(*) as total FROM {table_name}')
    data = cursor.fetchone() or {}
    return int(data.get('total', 0))


def chatbot_response(user_message):
    text = _normalize_text(user_message)
    intent = _detect_intent(text)

    if intent == 'empty':
        return {'response': 'Please enter a short question about attendance, users, or system help.'}

    greeting_responses = (
        'Hello! How can I help you today?',
        'Hi there! What would you like to know?',
        "Hey! I'm here to help you.",
        'Greetings! Ask me anything about the system.',
    )

    if intent == 'greeting':
        return {'response': random.choice(greeting_responses)}

    db = None
    cursor = None
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        if intent == 'count_students':
            total = _safe_count(cursor, 'users')
            return {'response': f'There are {total} students registered in the system.'}

        if intent == 'count_staff':
            total = _safe_count(cursor, 'staff_users')
            return {'response': f'There are {total} staff members registered.'}

        if intent == 'count_hod':
            total = _safe_count(cursor, 'hod_users')
            return {'response': f'There are {total} HODs in the system.'}

        if intent == 'today_attendance':
            today = date.today()

            cursor.execute('SELECT COUNT(*) as total FROM attendance WHERE att_date=%s', (today,))
            student = int((cursor.fetchone() or {}).get('total', 0))

            cursor.execute('SELECT COUNT(*) as total FROM staff_attendance WHERE att_date=%s', (today,))
            staff = int((cursor.fetchone() or {}).get('total', 0))

            cursor.execute('SELECT COUNT(*) as total FROM hod_attendance WHERE att_date=%s', (today,))
            hod = int((cursor.fetchone() or {}).get('total', 0))

            return {'response': f"Today's attendance:\nStudents: {student}\nStaff: {staff}\nHOD: {hod}"}

        if intent == 'about_system':
            return {'response': 'This is a Face Recognition Attendance System that automatically marks attendance using facial authentication.'}

        if intent == 'how_it_works':
            return {'response': 'The system captures a face through camera, verifies it using a trained SVM model, and marks attendance in the database.'}

        if intent == 'developer_info':
            return {'response': 'This system was developed as a smart attendance project using Flask, OpenCV, Machine Learning and MySQL.'}

        if intent == 'system_error':
            return {'response': 'If the system is not working, please check the camera connection, database connection, or restart the server.'}

        if intent == 'camera_issue':
            return {'response': 'Please ensure your camera is connected properly and no other application is using it.'}

        if intent == 'face_mismatch':
            return {'response': 'Face mismatch may happen due to poor lighting or different angle. Please try again with proper lighting.'}

        return {'response': 'I can help with: student/staff/HOD counts, today attendance, and troubleshooting camera or face-match issues.'}
    except Exception:
        return {'response': 'Sorry, I cannot process that request right now. Please try again in a moment.'}
    finally:
        try:
            if cursor is not None:
                cursor.close()
            if db is not None:
                db.close()
        except Exception:
            pass
