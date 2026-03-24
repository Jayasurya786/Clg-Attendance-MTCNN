import re
from datetime import datetime, date


USERNAME_RE = re.compile(r'^[A-Za-z0-9_]{3,30}$')
EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$')
MOBILE_RE = re.compile(r'^\d{10,15}$')


def sanitize_text(value, max_len=100):
    text = (value or '').strip()
    text = ' '.join(text.split())
    return text[:max_len]


def is_valid_username(username):
    return bool(USERNAME_RE.fullmatch(username or ''))


def is_valid_email(email, required=False):
    if not email:
        return not required
    return bool(EMAIL_RE.fullmatch(email))


def is_valid_mobile(mobile, required=False):
    if not mobile:
        return not required
    return bool(MOBILE_RE.fullmatch(mobile))


def parse_date(value):
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except Exception:
        return None


def is_valid_dob(dob_value):
    if dob_value is None:
        return False
    today = date.today()
    if dob_value > today:
        return False
    age = today.year - dob_value.year - ((today.month, today.day) < (dob_value.month, dob_value.day))
    return 15 <= age <= 100
