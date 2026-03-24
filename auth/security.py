import hmac
import os
import secrets
from functools import wraps
from flask import session, request, flash, redirect, url_for


_PROFILE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.webp')


def profile_image_relative_path(role, username):
    if not role or not username:
        return None

    base_upload_dir = os.path.join('static', 'uploads', 'profiles')
    app_root = os.getcwd()
    configured_upload_dir = None
    try:
        from flask import current_app

        app_root = current_app.root_path
        configured_upload_dir = current_app.config.get('PROFILE_UPLOAD_DIR')
    except Exception:
        pass

    upload_dir = configured_upload_dir or os.path.join(app_root, base_upload_dir)
    if not os.path.isabs(upload_dir):
        upload_dir = os.path.join(app_root, upload_dir)
    upload_dir = os.path.abspath(upload_dir)

    for ext in _PROFILE_EXTENSIONS:
        abs_path = os.path.join(upload_dir, f'{role}_{username}{ext}')
        if os.path.exists(abs_path):
            try:
                rel_path = os.path.relpath(abs_path, app_root).replace('\\', '/')
            except ValueError:
                # Fallback for edge cases on Windows drive/mount differences.
                rel_path = os.path.join(base_upload_dir, os.path.basename(abs_path)).replace('\\', '/')
            return rel_path
    return None


def dashboard_endpoint_for_role(role):
    if role == 'admin':
        return 'web.admin_dashboard'
    if role == 'staff':
        return 'web.staff_dashboard'
    if role == 'hod':
        return 'web.hod_dashboard'
    if role == 'student':
        return 'web.student_dashboard'
    return 'web.index'


def get_or_create_csrf_token():
    token = session.get('_csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['_csrf_token'] = token
    return token


def current_session_user():
    if 'student' in session:
        return 'student', session['student']
    if 'staff' in session:
        return 'staff', session['staff']
    if 'hod' in session:
        return 'hod', session['hod']
    if 'admin' in session:
        return 'admin', session['admin']
    return None, None


def role_required(*allowed_roles):
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(*args, **kwargs):
            role, _ = current_session_user()
            if role in allowed_roles:
                return view_func(*args, **kwargs)

            if 'admin' in allowed_roles:
                flash('Please log in as admin first.')
                return redirect(url_for('web.admin_login'))
            if 'staff' in allowed_roles and len(allowed_roles) == 1:
                flash('Please log in as staff first.')
                return redirect(url_for('web.staff_login'))
            if 'hod' in allowed_roles and len(allowed_roles) == 1:
                flash('Please log in as HOD first.')
                return redirect(url_for('web.hod_login'))

            flash('Please login first.')
            return redirect(url_for('web.student_login'))
        return wrapper
    return decorator


def init_security(app):
    @app.context_processor
    def inject_csrf_token():
        role, username = current_session_user()
        profile_rel_path = profile_image_relative_path(role, username)

        nav_user = {
            'logged_in': bool(role and username),
            'role': role,
            'username': username,
            'profile_image': url_for('static', filename='assets/images/default_profile.svg'),
            'dashboard_url': url_for(dashboard_endpoint_for_role(role)) if role else url_for('web.index'),
            'profile_url': url_for('web.profile') if role else '',
        }
        if profile_rel_path:
            nav_user['profile_image'] = url_for('static', filename=profile_rel_path.replace('static/', '', 1))

        return {
            'csrf_token': get_or_create_csrf_token,
            'nav_user': nav_user,
        }

    @app.before_request
    def enforce_csrf_protection():
        if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
            return None

        token_from_request = request.form.get('csrf_token') or request.headers.get('X-CSRFToken')
        token_from_session = session.get('_csrf_token')

        if token_from_request and token_from_session and hmac.compare_digest(token_from_request, token_from_session):
            return None

        if request.is_json:
            return {'error': 'Invalid or missing CSRF token.'}, 400

        flash('Invalid or missing CSRF token. Please try again.')
        return redirect(request.url)
