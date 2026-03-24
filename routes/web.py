import os

from flask import Blueprint, render_template, request, redirect, session, url_for, flash, Response, current_app, stream_with_context
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import secrets

from auth.security import role_required, current_session_user
from auth.admin_auth import authenticate_admin
from models.db import get_db
from ml.face_service import (
    start_enrollment,
    generate_frames_enroll,
    get_camera_diag,
    clear_verification,
    generate_frames_verify,
    peek_verification,
    pop_verification,
    training_job_status,
    latest_training_job_id,
    request_stream_stop,
)
from services.attendance_service import (
    mark_attendance,
    get_attendance_for_user,
    get_all_attendance,
    get_dashboard_analytics,
)
from services.chatbot_service import chatbot_response
from services.report_queue import enqueue_report_job, get_report_job_status
from services.reporting_service import generate_and_send_report
from services.validation import (
    sanitize_text,
    is_valid_username,
    is_valid_email,
    is_valid_mobile,
    parse_date,
    is_valid_dob,
)


web_bp = Blueprint('web', __name__)


@web_bp.route('/')
def index():
    return render_template('index.html')


def _role_to_user_table(role):
    if role == 'staff':
        return 'staff_users'
    if role == 'hod':
        return 'hod_users'
    if role == 'admin':
        return 'admins'
    return 'users'


def _allowed_profile_fields(role, has_admin_email=True):
    if role == 'student':
        return {'name', 'mobile', 'email'}
    if role in ('staff', 'hod'):
        return {'name', 'mobile', 'email', 'department'}
    if role == 'admin' and has_admin_email:
        return {'email'}
    return set()


def _save_profile_image(role, username, upload_file):
    if not upload_file or not upload_file.filename:
        return None

    upload_dir = current_app.config['PROFILE_UPLOAD_DIR']
    os.makedirs(upload_dir, exist_ok=True)

    file_name = secure_filename(upload_file.filename)
    ext = os.path.splitext(file_name)[1].lower()
    if ext not in ('.png', '.jpg', '.jpeg', '.webp'):
        raise ValueError('Only PNG, JPG, JPEG, and WEBP files are allowed.')

    upload_file.stream.seek(0, os.SEEK_END)
    size_bytes = upload_file.stream.tell()
    upload_file.stream.seek(0)

    max_bytes = int(current_app.config.get('MAX_PROFILE_IMAGE_SIZE_MB', 3)) * 1024 * 1024
    if size_bytes > max_bytes:
        raise ValueError(f'Profile image is too large. Max size is {current_app.config.get("MAX_PROFILE_IMAGE_SIZE_MB", 3)} MB.')

    base_name = f'{role}_{username}'
    for old_ext in ('.png', '.jpg', '.jpeg', '.webp'):
        old_path = os.path.join(upload_dir, f'{base_name}{old_ext}')
        if os.path.exists(old_path):
            os.remove(old_path)

    destination = os.path.join(upload_dir, f'{base_name}{ext}')
    upload_file.save(destination)
    return destination


def _count_face_images(folder_path):
    if not os.path.isdir(folder_path):
        return 0
    total = 0
    for entry in os.scandir(folder_path):
        if not entry.is_file():
            continue
        ext = os.path.splitext(entry.name)[1].lower()
        if ext in ('.jpg', '.jpeg', '.png', '.webp'):
            total += 1
    return total


def _resolve_faces_root():
    faces_root = current_app.config.get('FACES_DIR', 'faces')
    if not os.path.isabs(faces_root):
        faces_root = os.path.join(current_app.root_path, faces_root)
    return os.path.abspath(faces_root)


def _sync_face_enrolled_if_ready(cursor, db, role, username, face_enrolled_flag):
    if bool(face_enrolled_flag):
        return True

    max_images = int(current_app.config.get('MAX_IMAGES_PER_PERSON', 10))
    faces_root = _resolve_faces_root()

    username = str(username or '').strip()
    lowered = username.lower()
    role_prefix = f'{role}_'
    unprefixed = username[len(role_prefix):] if lowered.startswith(role_prefix) else username

    # Support both current and legacy folder naming patterns.
    candidates = [
        f'{role}_{username}',
        f'{role}_{unprefixed}',
        username,
        unprefixed,
        f'users_{username}',
        f'users_{unprefixed}',
    ]

    best_count = 0
    for folder_name in dict.fromkeys(candidates):
        count = _count_face_images(os.path.join(faces_root, folder_name))
        if count > best_count:
            best_count = count

    # Allow verification if at least one face image exists,
    # but only mark face_enrolled=True when full target is reached.
    if best_count <= 0:
        return False

    if best_count >= max_images:
        table = _role_to_user_table(role)
        cursor.execute(f'UPDATE {table} SET face_enrolled=%s WHERE username=%s', (True, username))
        db.commit()

    return True


def _is_face_ready_for_user(role, username):
    table = _role_to_user_table(role)
    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        cursor.execute(f'SELECT face_enrolled FROM {table} WHERE username=%s', (username,))
        row = cursor.fetchone() or {}
        return _sync_face_enrolled_if_ready(cursor, db, role, username, row.get('face_enrolled'))
    finally:
        cursor.close()
        db.close()


@web_bp.route('/admin_login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = sanitize_text(request.form.get('username', ''), 50)
        password = request.form.get('password', '')

        if not username or not password:
            flash('Username and password are required.')
            return render_template('admin_login.html')

        if not is_valid_username(username):
            flash('Invalid username format.')
            return render_template('admin_login.html')

        ok, admin_username, error_message = authenticate_admin(username, password)
        if ok:
            session.clear()
            session['admin'] = admin_username
            return redirect(url_for('web.admin_dashboard'))

        flash(error_message or 'Invalid admin credentials')
    return render_template('admin_login.html')


@web_bp.route('/admin_dashboard')
@role_required('admin')
def admin_dashboard():
    analytics = get_dashboard_analytics(days=7)
    return render_template('admin_dashboard.html', active_page='admin_dashboard', analytics=analytics)


@web_bp.route('/admin_add_user', methods=['GET', 'POST'])
@role_required('admin')
def admin_add_user():
    if request.method == 'POST':
        name = sanitize_text(request.form.get('name'), 100)
        mobile = sanitize_text(request.form.get('mobile'), 15)
        email = sanitize_text(request.form.get('email'), 100).lower()
        dob_raw = sanitize_text(request.form.get('dob'), 20)
        username = sanitize_text(request.form.get('username'), 50)
        password_raw = request.form.get('password', '')

        dob_value = parse_date(dob_raw)

        if not name:
            flash('Name is required.')
            return render_template('add_user.html')
        if not is_valid_mobile(mobile, required=True):
            flash('Invalid mobile number. Use 10 to 15 digits.')
            return render_template('add_user.html')
        if not is_valid_email(email, required=True):
            flash('Invalid email address.')
            return render_template('add_user.html')
        if not is_valid_dob(dob_value):
            flash('Invalid DOB. Allowed age range is 15 to 100 years.')
            return render_template('add_user.html')
        if not is_valid_username(username):
            flash('Invalid username. Use 3-30 letters, numbers, or underscore.')
            return render_template('add_user.html')
        if len(password_raw) < 8:
            flash('Password must be at least 8 characters long.')
            return render_template('add_user.html')

        password = generate_password_hash(password_raw)

        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute(
                '''
                INSERT INTO users (name, mobile, email, dob, username, password, face_enrolled)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ''',
                (name, mobile, email, dob_value, username, password, False),
            )
            db.commit()
            return redirect(url_for('web.enroll_face', role='student', username=username))
        except Exception:
            flash('Username already exists or DB error!')
        finally:
            cursor.close()
            db.close()

    return render_template('add_user.html')


@web_bp.route('/admin_add_staff', methods=['GET', 'POST'])
@role_required('admin')
def admin_add_staff():
    if request.method == 'POST':
        name = sanitize_text(request.form.get('name'), 100)
        mobile = sanitize_text(request.form.get('mobile'), 15)
        email = sanitize_text(request.form.get('email'), 100).lower()
        department = sanitize_text(request.form.get('department'), 100)
        username = sanitize_text(request.form.get('username'), 50)
        password_raw = request.form.get('password', '')

        if not name:
            flash('Name is required.')
            return render_template('add_staff.html')
        if not is_valid_mobile(mobile, required=False):
            flash('Invalid mobile number. Use 10 to 15 digits.')
            return render_template('add_staff.html')
        if not is_valid_email(email, required=False):
            flash('Invalid email address.')
            return render_template('add_staff.html')
        if not is_valid_username(username):
            flash('Invalid username. Use 3-30 letters, numbers, or underscore.')
            return render_template('add_staff.html')
        if len(password_raw) < 8:
            flash('Password must be at least 8 characters long.')
            return render_template('add_staff.html')

        password = generate_password_hash(password_raw)

        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute(
                '''
                INSERT INTO staff_users (name, mobile, email, department, username, password, face_enrolled)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ''',
                (name, mobile, email, department, username, password, False),
            )
            db.commit()
            return redirect(url_for('web.enroll_face', role='staff', username=username))
        except Exception:
            flash('Username already exists or DB error!')
        finally:
            cursor.close()
            db.close()

    return render_template('add_staff.html')


@web_bp.route('/admin_add_hod', methods=['GET', 'POST'])
@role_required('admin')
def admin_add_hod():
    if request.method == 'POST':
        name = sanitize_text(request.form.get('name'), 100)
        mobile = sanitize_text(request.form.get('mobile'), 15)
        email = sanitize_text(request.form.get('email'), 100).lower()
        department = sanitize_text(request.form.get('department'), 100)
        username = sanitize_text(request.form.get('username'), 50)
        password_raw = request.form.get('password', '')

        if not name:
            flash('Name is required.')
            return render_template('add_hod.html')
        if not is_valid_mobile(mobile, required=False):
            flash('Invalid mobile number. Use 10 to 15 digits.')
            return render_template('add_hod.html')
        if not is_valid_email(email, required=False):
            flash('Invalid email address.')
            return render_template('add_hod.html')
        if not is_valid_username(username):
            flash('Invalid username. Use 3-30 letters, numbers, or underscore.')
            return render_template('add_hod.html')
        if len(password_raw) < 8:
            flash('Password must be at least 8 characters long.')
            return render_template('add_hod.html')

        password = generate_password_hash(password_raw)

        db = get_db()
        cursor = db.cursor()
        try:
            cursor.execute(
                '''
                INSERT INTO hod_users (name, mobile, email, department, username, password, face_enrolled)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ''',
                (name, mobile, email, department, username, password, False),
            )
            db.commit()
            return redirect(url_for('web.enroll_face', role='hod', username=username))
        except Exception:
            flash('Username already exists or DB error!')
        finally:
            cursor.close()
            db.close()

    return render_template('add_hod.html')


@web_bp.route('/enroll_face/<role>/<username>')
@role_required('admin')
def enroll_face(role, username):
    old_token = session.get('enroll_token')
    request_stream_stop(old_token)
    enroll_token = secrets.token_urlsafe(24)
    session['enroll_token'] = enroll_token
    ok, err = start_enrollment(role, username, enroll_token)
    if not ok:
        flash(err or 'Could not start enrollment.')
        return redirect(url_for('web.admin_dashboard'))
    return render_template('enroll_face.html', username=username, role=role, enroll_token=enroll_token)


@web_bp.route('/video_feed_enroll')
@role_required('admin')
def video_feed_enroll():
    enroll_token = request.args.get('token') or session.get('enroll_token')
    # Clear previous training status and prepare to capture latest after enrollment finishes.
    return Response(stream_with_context(generate_frames_enroll(enroll_token)), mimetype='multipart/x-mixed-replace; boundary=frame')


@web_bp.route('/enroll_complete')
@role_required('admin')
def enroll_complete():
    flash('Face enrollment complete (or stopped). If 50 images were recorded training will run.')
    return redirect(url_for('web.admin_dashboard'))


@web_bp.route('/training_status')
@role_required('admin')
def training_status():
    job_id = request.args.get('job_id') or latest_training_job_id()
    status = training_job_status(job_id)
    return status


@web_bp.route('/report_export', methods=['POST'])
@role_required('admin')
def report_export():
    report_type = sanitize_text(request.form.get('report_type', 'daily'), 20).lower()
    if report_type not in ('daily', 'weekly', 'monthly'):
        flash('Invalid report type. Use daily, weekly, or monthly.')
        return redirect(url_for('web.admin_dashboard'))

    start_date = sanitize_text(request.form.get('start_date', ''), 20) or None
    end_date = sanitize_text(request.form.get('end_date', ''), 20) or None

    try:
        job_id = enqueue_report_job(report_type, start_date, end_date)
        flash(f'{report_type.title()} export queued. Job ID: {job_id}')
    except Exception as queue_exc:
        current_app.logger.exception('Report queue unavailable; using synchronous fallback: %s', queue_exc)
        try:
            result = generate_and_send_report(current_app.config, report_type, start_date, end_date)
            report_path = result.get('report_path', '')
            detail = result.get('detail', '')

            if result.get('ok'):
                flash(f"Queue unavailable, but report generated and emailed successfully. {detail}")
            else:
                # Common case: SMTP not configured. Keep report generation useful.
                flash(
                    f"Queue unavailable. Report generated at {report_path}. Email not sent: {detail}"
                )
        except Exception as fallback_exc:
            current_app.logger.exception('Synchronous report fallback failed: %s', fallback_exc)
            flash(
                f"Could not queue report export and fallback failed. Check Redis/worker and SMTP settings. "
                f"Queue error: {queue_exc}"
            )

    return redirect(url_for('web.admin_dashboard'))


@web_bp.route('/report_status')
@role_required('admin')
def report_status():
    job_id = request.args.get('job_id')
    return get_report_job_status(job_id)


@web_bp.route('/login', methods=['GET', 'POST'])
def student_login():
    if request.method == 'POST':
        username = sanitize_text(request.form.get('username'), 50)
        password = request.form.get('password', '')

        if not is_valid_username(username):
            flash('Invalid username format.')
            return render_template('login.html')

        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('SELECT * FROM users WHERE username=%s', (username,))
        user = cursor.fetchone()

        if user and check_password_hash(user['password'], password):
            enrolled = _sync_face_enrolled_if_ready(cursor, db, 'student', username, user.get('face_enrolled'))
            session.clear()
            session['student'] = username
            if not enrolled:
                flash('Face not enrolled yet. You can log in, but complete enrollment to use face attendance.')
            cursor.close()
            db.close()
            return redirect(url_for('web.student_dashboard'))
        else:
            cursor.close()
            db.close()
            flash('Invalid credentials')
    return render_template('login.html')


@web_bp.route('/student_dashboard')
@role_required('student')
def student_dashboard():
    return render_template('user_dashboard.html', username=session['student'], active_page='dashboard')


@web_bp.route('/staff_login', methods=['GET', 'POST'])
def staff_login():
    if request.method == 'POST':
        username = sanitize_text(request.form.get('username'), 50)
        password = request.form.get('password', '')

        if not is_valid_username(username):
            flash('Invalid username format.')
            return render_template('staff_login.html')

        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('SELECT * FROM staff_users WHERE username=%s', (username,))
        user = cursor.fetchone()

        if user and check_password_hash(user['password'], password):
            enrolled = _sync_face_enrolled_if_ready(cursor, db, 'staff', username, user.get('face_enrolled'))
            session.clear()
            session['staff'] = username
            if not enrolled:
                flash('Face not enrolled yet. You can log in, but complete enrollment to use face attendance.')
            cursor.close()
            db.close()
            return redirect(url_for('web.staff_dashboard'))
        else:
            cursor.close()
            db.close()
            flash('Invalid credentials')
    return render_template('staff_login.html')


@web_bp.route('/staff_dashboard')
@role_required('staff')
def staff_dashboard():
    return render_template('staff_dashboard.html', username=session['staff'], active_page='dashboard')


@web_bp.route('/hod_login', methods=['GET', 'POST'])
def hod_login():
    if request.method == 'POST':
        username = sanitize_text(request.form.get('username'), 50)
        password = request.form.get('password', '')

        if not is_valid_username(username):
            flash('Invalid username format.')
            return render_template('hod_login.html')

        db = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('SELECT * FROM hod_users WHERE username=%s', (username,))
        user = cursor.fetchone()

        if user and check_password_hash(user['password'], password):
            enrolled = _sync_face_enrolled_if_ready(cursor, db, 'hod', username, user.get('face_enrolled'))
            session.clear()
            session['hod'] = username
            if not enrolled:
                flash('Face not enrolled yet. You can log in, but complete enrollment to use face attendance.')
            cursor.close()
            db.close()
            return redirect(url_for('web.hod_dashboard'))
        else:
            cursor.close()
            db.close()
            flash('Invalid credentials')
    return render_template('hod_login.html')


@web_bp.route('/hod_dashboard')
@role_required('hod')
def hod_dashboard():
    return render_template('hod_dashboard.html', username=session['hod'], active_page='dashboard')


@web_bp.route('/profile', methods=['GET', 'POST'])
@role_required('student', 'staff', 'hod', 'admin')
def profile():
    role, username = current_session_user()
    table = _role_to_user_table(role)

    db = get_db()
    cursor = db.cursor(dictionary=True)
    try:
        has_admin_email = True
        if role == 'admin':
            cursor.execute("SHOW COLUMNS FROM admins LIKE 'email'")
            has_admin_email = bool(cursor.fetchone())

        if request.method == 'POST':
            allowed_fields = _allowed_profile_fields(role, has_admin_email=has_admin_email)
            updates = {}

            if 'name' in allowed_fields:
                name = sanitize_text(request.form.get('name', ''), 100)
                if not name:
                    flash('Name is required.')
                    return redirect(url_for('web.profile'))
                updates['name'] = name

            if 'mobile' in allowed_fields:
                mobile = sanitize_text(request.form.get('mobile', ''), 15)
                if not is_valid_mobile(mobile, required=False):
                    flash('Invalid mobile number. Use 10 to 15 digits.')
                    return redirect(url_for('web.profile'))
                updates['mobile'] = mobile

            if 'email' in allowed_fields:
                email = sanitize_text(request.form.get('email', ''), 100).lower()
                if not is_valid_email(email, required=False):
                    flash('Invalid email address.')
                    return redirect(url_for('web.profile'))
                updates['email'] = email

            if 'department' in allowed_fields:
                updates['department'] = sanitize_text(request.form.get('department', ''), 100)

            if updates:
                set_clause = ', '.join([f'{key}=%s' for key in updates.keys()])
                sql = f'UPDATE {table} SET {set_clause} WHERE username=%s'
                cursor.execute(sql, tuple(list(updates.values()) + [username]))

            try:
                _save_profile_image(role, username, request.files.get('profile_image'))
            except ValueError as exc:
                flash(str(exc))
                db.rollback()
                return redirect(url_for('web.profile'))

            db.commit()
            flash('Profile updated successfully.')
            return redirect(url_for('web.profile'))

        cursor.execute(f'SELECT * FROM {table} WHERE username=%s', (username,))
        profile_data = cursor.fetchone() or {}
    finally:
        cursor.close()
        db.close()

    return render_template('profile.html', profile=profile_data, role=role, active_page='profile')


@web_bp.route('/verify_face')
@role_required('student', 'staff', 'hod')
def verify_face():
    user_role, expected_user = current_session_user()
    if not _is_face_ready_for_user(user_role, expected_user):
        flash('Face enrollment is incomplete for this account. Please enroll first and try again.')
        if user_role == 'staff':
            return redirect(url_for('web.staff_dashboard'))
        if user_role == 'hod':
            return redirect(url_for('web.hod_dashboard'))
        return redirect(url_for('web.student_dashboard'))

    old_token = session.get('verify_token')
    request_stream_stop(old_token)
    verify_token = secrets.token_urlsafe(24)
    session['verify_token'] = verify_token
    clear_verification(verify_token)
    return render_template('verify_face.html', verified=False, active_page='verify_face', user_role=user_role)


@web_bp.route('/video_feed')
@role_required('student', 'staff', 'hod')
def video_feed():
    request_token = request.args.get('token')
    session_token = session.get('verify_token')
    verify_token = request_token or session_token

    if not verify_token or verify_token != session_token:
        return Response(status=400)

    role, username = current_session_user()
    expected_identity = {'role': role, 'username': username}
    return Response(stream_with_context(generate_frames_verify(expected_identity, verify_token)), mimetype='multipart/x-mixed-replace; boundary=frame')


@web_bp.route('/verify_status')
@role_required('student', 'staff', 'hod')
def verify_status():
    verify_token = session.get('verify_token')
    if not verify_token:
        return {'found': False, 'done': True, 'reason': 'missing_token', 'matched': False}

    result = peek_verification(verify_token)
    if not result:
        return {'found': False, 'done': False}

    return {
        'found': True,
        'done': True,
        'matched': bool(result.get('matched')),
        'reason': result.get('reason', 'unknown'),
        'liveness_passed': bool(result.get('liveness_passed')),
    }


@web_bp.route('/camera_diagnostics')
@role_required('student', 'staff', 'hod', 'admin')
def camera_diagnostics():
    token = request.args.get('token')
    if not token:
        return {'found': False, 'error': 'missing_token'}, 400

    allowed_tokens = {session.get('verify_token'), session.get('enroll_token')}
    if token not in allowed_tokens:
        return {'found': False, 'error': 'invalid_token'}, 403

    diag = get_camera_diag(token)
    if not diag:
        return {'found': False}

    return {
        'found': True,
        'opened': bool(diag.get('opened')),
        'reason': diag.get('reason', 'unknown'),
        'selected_index': diag.get('selected_index'),
        'selected_backend': diag.get('selected_backend'),
        'selected_attempt': diag.get('selected_attempt'),
        'attempts': diag.get('attempts', []),
        'updated_at_epoch': diag.get('updated_at_epoch'),
    }


@web_bp.route('/verify_result')
@role_required('student', 'staff', 'hod')
def verify_result():
    role, username = current_session_user()
    verify_token = session.get('verify_token')
    result = pop_verification(verify_token)
    is_matched = bool(result.get('matched'))

    if is_matched:
        marked = mark_attendance(username, role=role)
        if marked:
            flash('Face matched - attendance marked for today.')
        else:
            flash('Face matched - attendance was already marked for today (or DB error).')

        if role == 'student':
            return redirect(url_for('web.student_dashboard'))
        if role == 'staff':
            return redirect(url_for('web.staff_dashboard'))
        return redirect(url_for('web.hod_dashboard'))

    reason = result.get('reason')

    if reason == 'camera_unavailable':
        flash('Camera is unavailable or busy. Close other apps using webcam and retry.')
    elif reason == 'camera_read_failed':
        flash('Camera stream became unstable. Please retry and keep webcam free from other apps.')
    elif reason == 'no_face_detected':
        flash('No face was detected clearly. Improve lighting and face the camera directly.')
    elif reason == 'liveness_failed':
        flash('Liveness check failed. Please retry with natural head movement/blink.')
    elif reason == 'stopped':
        flash('Verification was interrupted. Please try again.')
    else:
        flash('Face did not match your account. Please retry.')

    # Keep user logged in and send back to verification instead of login page.
    return redirect(url_for('web.verify_face'))


@web_bp.route('/my_attendance')
@role_required('student', 'staff', 'hod')
def my_attendance():
    role, username = current_session_user()
    records = get_attendance_for_user(username, role=role)
    return render_template('my_attendance.html', username=username, records=records, role=role, active_page='my_attendance', user_role=role)


@web_bp.route('/attendance_admin', methods=['GET', 'POST'])
@role_required('admin')
def attendance_admin():
    filter_username = None
    filter_date = None
    filter_date_str = ''

    if request.method == 'POST':
        raw_username = sanitize_text(request.form.get('username'), 50)
        raw_date = sanitize_text(request.form.get('att_date'), 20)

        if raw_username:
            if is_valid_username(raw_username):
                filter_username = raw_username
            else:
                flash('Invalid username filter format.')

        if raw_date:
            parsed = parse_date(raw_date)
            if parsed:
                filter_date = parsed
                filter_date_str = raw_date
            else:
                flash('Invalid date filter.')

    student_records = get_all_attendance(filter_username=filter_username, filter_date=filter_date, role='student')
    staff_records = get_all_attendance(filter_username=filter_username, filter_date=filter_date, role='staff')
    hod_records = get_all_attendance(filter_username=filter_username, filter_date=filter_date, role='hod')

    return render_template(
        'attendance_admin.html',
        student_records=student_records,
        staff_records=staff_records,
        hod_records=hod_records,
        filter_username=filter_username or '',
        filter_date=filter_date_str,
    )


@web_bp.route('/chatbot', methods=['POST'])
def chatbot():
    user_message = request.json.get('message', '') if request.is_json else ''
    return chatbot_response(user_message)


@web_bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('web.student_login'))
