import os
import cv2
import time
import numpy as np
import pickle
import json
import subprocess
import sys
import shutil
from collections import deque
from threading import Lock
from flask import current_app, has_app_context
from models.db import get_db
from services.training_queue import enqueue_training_job, get_training_job_status


face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')

_svm_model = None
_label_encoder = None
_model_signature = None
_model_algorithm = 'svm'

_enrollment_lock = Lock()
_enrollment_sessions = {}

_verification_lock = Lock()
_verification_results = {}

_training_lock = Lock()
_last_training_job_id = None

_camera_lock = Lock()
_camera_owner = None
_camera_owner_since = 0.0
_stop_tokens = set()
_camera_diagnostics = {}


def _cfg(name, default=None):
    if has_app_context():
        return current_app.config.get(name, default)
    return default


def _backend_name(backend_flag):
    if backend_flag is None:
        return 'any'
    if hasattr(cv2, 'CAP_DSHOW') and backend_flag == cv2.CAP_DSHOW:
        return 'dshow'
    if hasattr(cv2, 'CAP_MSMF') and backend_flag == cv2.CAP_MSMF:
        return 'msmf'
    return str(backend_flag)


def _update_camera_diag(owner_token, payload):
    if not owner_token:
        return
    with _camera_lock:
        previous = _camera_diagnostics.get(owner_token, {})
        merged = dict(previous)
        merged.update(payload or {})
        merged['updated_at_epoch'] = time.time()
        _camera_diagnostics[owner_token] = merged


def get_camera_diag(owner_token):
    if not owner_token:
        return None
    with _camera_lock:
        diag = _camera_diagnostics.get(owner_token)
        return dict(diag) if isinstance(diag, dict) else None


def _camera_backend_flags():
    backend = str(_cfg('CAMERA_BACKEND', 'auto')).strip().lower()

    candidates = []
    if backend in ('auto', 'dshow') and hasattr(cv2, 'CAP_DSHOW'):
        candidates.append(cv2.CAP_DSHOW)
    if backend in ('auto', 'msmf') and hasattr(cv2, 'CAP_MSMF'):
        candidates.append(cv2.CAP_MSMF)

    # Always include CAP_ANY fallback as last option.
    if None not in candidates:
        candidates.append(None)

    # Deduplicate while preserving order.
    seen = set()
    flags = []
    for item in candidates:
        key = ('none' if item is None else item)
        if key in seen:
            continue
        seen.add(key)
        flags.append(item)
    return flags


def _camera_candidate_indexes():
    candidates = []
    primary = int(_cfg('CAMERA_INDEX', 0))
    candidates.append(primary)

    raw_fallback = str(_cfg('CAMERA_FALLBACK_INDEXES', '1,2')).strip()
    for token in raw_fallback.split(','):
        token = token.strip()
        if not token:
            continue
        try:
            value = int(token)
        except ValueError:
            continue
        if value not in candidates:
            candidates.append(value)
    return candidates


def _open_camera(index, backend_flag):
    if backend_flag is None:
        return cv2.VideoCapture(index)
    return cv2.VideoCapture(index, backend_flag)


def request_stream_stop(token):
    if not token:
        return
    with _camera_lock:
        _stop_tokens.add(token)


def _consume_stop_request(token):
    with _camera_lock:
        if token in _stop_tokens:
            _stop_tokens.discard(token)
            return True
    return False


def _clear_stale_owner_locked(now_ts):
    global _camera_owner, _camera_owner_since
    lock_timeout = int(_cfg('CAMERA_LOCK_TIMEOUT_SEC', 8))
    if _camera_owner is not None and _camera_owner_since > 0 and (now_ts - _camera_owner_since) > lock_timeout:
        if has_app_context():
            current_app.logger.warning('Clearing stale camera owner token after timeout=%ss', lock_timeout)
        _camera_owner = None
        _camera_owner_since = 0.0


def _camera_has_valid_frame(cam, warmup_reads=8):
    if cam is None or not cam.isOpened():
        return False

    for _ in range(max(1, warmup_reads)):
        time.sleep(0.04)
        ok, frame = cam.read()
        if not ok or frame is None:
            continue

        # Accept any non-empty frame; some valid cameras start very dark and brighten later.
        try:
            if frame.size == 0:
                continue
        except Exception:
            continue

        return True
    return False


def _read_frame_with_retry(cam, retries=4, delay_sec=0.04):
    for _ in range(max(1, retries)):
        ok, frame = cam.read()
        if ok and frame is not None:
            return True, frame
        time.sleep(delay_sec)
    return False, None


def _message_frame_bytes(line1, line2=''):
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    cv2.putText(frame, line1, (30, 220), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 140, 255), 2)
    if line2:
        cv2.putText(frame, line2, (30, 260), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)
    ok, buffer = cv2.imencode('.jpg', frame)
    if not ok:
        return b''
    return (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')


def normalize_label(pred_label):
    if not isinstance(pred_label, str):
        return pred_label
    for prefix in ('staff_', 'hod_', 'student_', 'users_'):
        if pred_label.startswith(prefix):
            return pred_label.split(prefix, 1)[1]
    if '_' in pred_label:
        return pred_label.split('_', 1)[1]
    return pred_label


def _normalize_username(value):
    return str(value or '').strip().lower()


def _prepare_face_vector(face_gray):
    face_prepared = _prepare_face_image(face_gray)
    if face_prepared is None:
        return None
    return face_prepared.flatten().reshape(1, -1)


def _prepare_face_image(face_gray):
    if face_gray is None:
        return None
    try:
        resized = cv2.resize(face_gray, (100, 100))
        normalized = cv2.equalizeHist(resized)
        return normalized
    except Exception:
        return None


def _expected_identity_candidates(expected_identity):
    role = None
    username = ''

    if isinstance(expected_identity, dict):
        role = (expected_identity.get('role') or '').strip().lower()
        username = str(expected_identity.get('username') or '').strip()
    elif isinstance(expected_identity, (tuple, list)) and len(expected_identity) >= 2:
        role = str(expected_identity[0] or '').strip().lower()
        username = str(expected_identity[1] or '').strip()
    else:
        username = str(expected_identity or '').strip()

    username_norm = _normalize_username(username)
    candidates = set()
    if username_norm:
        candidates.add(username_norm)
        candidates.add(f'users_{username_norm}')
    if role in ('student', 'staff', 'hod') and username_norm:
        candidates.add(f'{role}_{username_norm}')
    return candidates


def _legacy_paths():
    algorithm = str(_cfg('FACE_ALGORITHM', 'lbph')).strip().lower()
    if algorithm != 'svm':
        return {'encoder': 'label_encoder.pkl'}
    return {
        'model': 'face_recognition_model.pkl',
        'encoder': 'label_encoder.pkl',
    }


def _read_model_metadata_algorithm():
    metadata_path = _cfg('MODEL_METADATA_PATH', os.path.join('model', 'model_metadata.json'))
    if not metadata_path or not os.path.exists(metadata_path):
        return None
    try:
        with open(metadata_path, 'r', encoding='utf-8') as f:
            payload = json.load(f)
        algorithm = str(payload.get('algorithm', '')).strip().lower()
        return algorithm if algorithm in ('lbph', 'svm') else None
    except Exception:
        return None


def _ensure_model_artifacts_path():
    """Ensure standardized model directory and opportunistically migrate legacy artifacts."""
    model_path = current_app.config['MODEL_PATH']
    encoder_path = current_app.config['ENCODER_PATH']

    os.makedirs(os.path.dirname(model_path), exist_ok=True)
    os.makedirs(os.path.dirname(encoder_path), exist_ok=True)

    legacy = _legacy_paths()
    if 'model' in legacy and not os.path.exists(model_path) and os.path.exists(legacy['model']):
        shutil.copy2(legacy['model'], model_path)
        current_app.logger.info('Migrated legacy model artifact to %s', model_path)
    if 'encoder' in legacy and not os.path.exists(encoder_path) and os.path.exists(legacy['encoder']):
        shutil.copy2(legacy['encoder'], encoder_path)
        current_app.logger.info('Migrated legacy label encoder to %s', encoder_path)


def _current_model_signature():
    model_path = _cfg('MODEL_PATH', os.path.join('model', 'lbph_face_model.yml'))
    encoder_path = _cfg('ENCODER_PATH', os.path.join('model', 'label_encoder.pkl'))
    if not os.path.exists(model_path) or not os.path.exists(encoder_path):
        return None
    return (
        float(os.path.getmtime(model_path)),
        float(os.path.getmtime(encoder_path)),
    )


def _acquire_camera(owner_token):
    global _camera_owner, _camera_owner_since
    now_ts = time.time()
    attempt_log = []
    _update_camera_diag(owner_token, {'opened': False, 'attempts': attempt_log, 'reason': 'opening'})

    with _camera_lock:
        _clear_stale_owner_locked(now_ts)
        if _camera_owner is not None and _camera_owner != owner_token:
            _update_camera_diag(owner_token, {'opened': False, 'attempts': attempt_log, 'reason': 'camera_busy'})
            return None
        _camera_owner = owner_token
        _camera_owner_since = now_ts

    for index in _camera_candidate_indexes():
        for backend_flag in _camera_backend_flags():
            backend_text = _backend_name(backend_flag)
            for attempt in range(1, 4):
                attempt_entry = {
                    'index': index,
                    'backend': backend_text,
                    'attempt': attempt,
                    'opened': False,
                    'valid_frame': False,
                }
                cam = None
                try:
                    cam = _open_camera(index, backend_flag)
                    attempt_entry['opened'] = bool(cam is not None and cam.isOpened())
                    if attempt_entry['opened']:
                        attempt_entry['valid_frame'] = bool(_camera_has_valid_frame(cam, warmup_reads=10))
                except Exception as exc:
                    attempt_entry['error'] = str(exc)

                attempt_log.append(attempt_entry)
                _update_camera_diag(owner_token, {'opened': False, 'attempts': attempt_log, 'reason': 'opening'})

                if attempt_entry['opened'] and attempt_entry['valid_frame']:
                    _update_camera_diag(
                        owner_token,
                        {
                            'opened': True,
                            'selected_index': index,
                            'selected_backend': backend_text,
                            'selected_attempt': attempt,
                            'attempts': attempt_log,
                            'reason': 'ok',
                        },
                    )
                    current_app.logger.info('Camera opened with index=%s backend=%s attempt=%s', index, backend_flag, attempt)
                    return cam
                try:
                    if cam is not None:
                        cam.release()
                except Exception:
                    pass
                time.sleep(0.08)
            current_app.logger.warning('Camera candidate failed index=%s backend=%s', index, backend_flag)

    _update_camera_diag(owner_token, {'opened': False, 'attempts': attempt_log, 'reason': 'all_candidates_failed'})
    _release_camera(owner_token, None)
    return None


def _release_camera(owner_token, cam):
    global _camera_owner, _camera_owner_since
    try:
        if cam is not None and cam.isOpened():
            cam.release()
    except Exception:
        pass

    with _camera_lock:
        if _camera_owner == owner_token:
            _camera_owner = None
            _camera_owner_since = 0.0
        _stop_tokens.discard(owner_token)


def load_model_and_encoder():
    global _svm_model, _label_encoder, _model_signature, _model_algorithm
    try:
        _ensure_model_artifacts_path()
        model_path = current_app.config['MODEL_PATH']
        encoder_path = current_app.config['ENCODER_PATH']
        configured_algorithm = str(_cfg('FACE_ALGORITHM', 'lbph')).strip().lower()
        metadata_algorithm = _read_model_metadata_algorithm()

        lbph_supported = hasattr(cv2, 'face') and hasattr(cv2.face, 'LBPHFaceRecognizer_create')

        candidate_algorithms = []
        for candidate in (configured_algorithm, metadata_algorithm, 'lbph', 'svm'):
            if candidate in ('lbph', 'svm') and candidate not in candidate_algorithms:
                candidate_algorithms.append(candidate)

        if os.path.exists(model_path) and os.path.exists(encoder_path):
            loaded = False
            last_error = None

            for algorithm in candidate_algorithms:
                try:
                    if algorithm == 'lbph':
                        if not lbph_supported:
                            continue
                        model = cv2.face.LBPHFaceRecognizer_create()
                        model.read(model_path)
                        _svm_model = model
                        _model_algorithm = 'lbph'
                    else:
                        with open(model_path, 'rb') as model_file:
                            _svm_model = pickle.load(model_file)
                        _model_algorithm = 'svm'

                    loaded = True
                    break
                except Exception as exc:
                    last_error = exc
                    continue

            if not loaded:
                if last_error is not None:
                    raise last_error
                raise RuntimeError('No compatible model loader available for current environment.')

            with open(encoder_path, 'rb') as encoder_file:
                _label_encoder = pickle.load(encoder_file)
            _model_signature = _current_model_signature()
            current_app.logger.info('Model and label encoder loaded (algorithm=%s).', _model_algorithm)
            return True

        _svm_model = None
        _label_encoder = None
        _model_signature = None
        _model_algorithm = 'svm'
        current_app.logger.warning('Model or encoder not found.')
        return False
    except Exception as exc:
        current_app.logger.exception('Failed to load model/encoder: %s', exc)
        _svm_model = None
        _label_encoder = None
        _model_signature = None
        _model_algorithm = 'svm'
        return False


def trigger_training():
    global _last_training_job_id
    try:
        job_id = enqueue_training_job()
        with _training_lock:
            _last_training_job_id = job_id
        current_app.logger.info('Training job enqueued', extra={'job_id': job_id})
        return job_id
    except Exception as exc:
        current_app.logger.exception('Failed to enqueue training job: %s', exc)
        return None


def training_job_status(job_id):
    return get_training_job_status(job_id)


def latest_training_job_id():
    with _training_lock:
        return _last_training_job_id


def start_enrollment(role, username, enrollment_token):
    role = (role or '').lower()
    if role not in ('student', 'staff', 'hod'):
        return False, 'Invalid role for enrollment.'
    if not enrollment_token:
        return False, 'Missing enrollment token.'

    with _camera_lock:
        _clear_stale_owner_locked(time.time())
        if _camera_owner is not None and _camera_owner != enrollment_token:
            return False, 'Camera is busy. Please retry in a moment.'

    with _enrollment_lock:
        _enrollment_sessions[enrollment_token] = {
            'role': role,
            'username': username,
            'face_count': 0,
        }
    return True, None


def generate_frames_enroll(enrollment_token):
    if not enrollment_token:
        yield b''
        return

    with _enrollment_lock:
        state = _enrollment_sessions.get(enrollment_token)

    if not state:
        yield b''
        return

    role = state['role']
    username = state['username']

    max_images = current_app.config['MAX_IMAGES_PER_PERSON']
    faces_dir = current_app.config['FACES_DIR']
    save_path = os.path.join(faces_dir, f'{role}_{username}')
    os.makedirs(save_path, exist_ok=True)

    existing_files = [name for name in os.listdir(save_path) if os.path.isfile(os.path.join(save_path, name))]
    face_count = len(existing_files)

    with _enrollment_lock:
        if enrollment_token in _enrollment_sessions:
            _enrollment_sessions[enrollment_token]['face_count'] = face_count

    cam = _acquire_camera(enrollment_token)
    if cam is None:
        current_app.logger.warning('Camera busy/unavailable for enrollment token %s', enrollment_token)
        yield _message_frame_bytes('Camera not available', 'Close other apps using webcam and retry')
        return

    try:
        while face_count < max_images:
            if _consume_stop_request(enrollment_token):
                break
            success, frame = _read_frame_with_retry(cam)
            if not success:
                break

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(gray, scaleFactor=1.3, minNeighbors=5)

            if len(os.listdir(save_path)) >= max_images:
                break

            for (x, y, w, h) in faces:
                face_img = gray[y:y + h, x:x + w]
                face_count += 1
                with _enrollment_lock:
                    if enrollment_token in _enrollment_sessions:
                        _enrollment_sessions[enrollment_token]['face_count'] = face_count

                face_filename = f'{role}_{username}_{face_count}.jpg'
                try:
                    cv2.imwrite(os.path.join(save_path, face_filename), face_img)
                except Exception as exc:
                    current_app.logger.exception('Failed to write image: %s', exc)
                    face_count -= 1
                    continue
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
                break

            ok, buffer = cv2.imencode('.jpg', frame)
            if not ok:
                continue
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
            time.sleep(0.05)

        if len(os.listdir(save_path)) >= max_images:
            try:
                db = get_db()
                cursor = db.cursor()
                if role == 'staff':
                    cursor.execute('UPDATE staff_users SET face_enrolled = %s WHERE username = %s', (True, username))
                elif role == 'hod':
                    cursor.execute('UPDATE hod_users SET face_enrolled = %s WHERE username = %s', (True, username))
                else:
                    cursor.execute('UPDATE users SET face_enrolled = %s WHERE username = %s', (True, username))
                db.commit()
                cursor.close()
                db.close()
            except Exception as exc:
                current_app.logger.exception('DB update error after enrollment: %s', exc)
            trigger_training()
    finally:
        _release_camera(enrollment_token, cam)
        with _enrollment_lock:
            _enrollment_sessions.pop(enrollment_token, None)


def clear_verification(verify_token):
    with _verification_lock:
        _verification_results.pop(verify_token, None)


def pop_verification(verify_token):
    with _verification_lock:
        return _verification_results.pop(verify_token, {'matched': False, 'liveness_passed': False, 'reason': 'unknown'})


def peek_verification(verify_token):
    with _verification_lock:
        return _verification_results.get(verify_token)


def ensure_model_available():
    current_signature = _current_model_signature()
    if _svm_model is not None and _label_encoder is not None:
        if current_signature is not None and _model_signature is not None and current_signature != _model_signature:
            current_app.logger.info('Detected updated model artifacts; reloading model in memory.')
            return load_model_and_encoder()
        return True

    if load_model_and_encoder():
        return True

    try:
        current_app.logger.info('Model missing - invoking training to create model.')
        subprocess.run([sys.executable, 'train_model.py'], check=True)
        return load_model_and_encoder()
    except Exception as exc:
        current_app.logger.exception('Failed to auto-train model: %s', exc)
        return False


def generate_frames_verify(expected_identity, verify_token):
    if not verify_token:
        yield b''
        return

    expected_candidates = _expected_identity_candidates(expected_identity)

    cam = _acquire_camera(verify_token)
    if cam is None:
        current_app.logger.warning('Camera busy/unavailable for verification token %s', verify_token)
        with _verification_lock:
            _verification_results[verify_token] = {
                'matched': False,
                'liveness_passed': False,
                'reason': 'camera_unavailable',
            }
        yield _message_frame_bytes('Camera not available', 'Close other apps using webcam and retry')
        return

    start_time = time.time()
    verified = False
    max_verify_sec = int(_cfg('FACE_VERIFY_TIMEOUT_SEC', 25))

    prob_threshold = float(_cfg('FACE_MATCH_PROB_THRESHOLD', 0.45))
    consecutive_required = int(_cfg('FACE_MATCH_CONSECUTIVE_REQUIRED', 2))
    vote_window = int(_cfg('FACE_MATCH_VOTE_WINDOW', 6))
    vote_required = int(_cfg('FACE_MATCH_VOTE_REQUIRED', 4))

    vote_window = max(3, vote_window)
    vote_required = max(2, min(vote_required, vote_window))
    consecutive_required = max(1, consecutive_required)

    consecutive_count = 0
    recent_matches = deque(maxlen=vote_window)

    liveness_motion_min = float(current_app.config.get('LIVENESS_MOTION_MIN', 2.5))
    liveness_motion_max = float(current_app.config.get('LIVENESS_MOTION_MAX', 40.0))
    liveness_shift_min_px = int(current_app.config.get('LIVENESS_SHIFT_MIN_PX', 12))
    liveness_required_frames = int(current_app.config.get('LIVENESS_REQUIRED_FRAMES', 5))
    liveness_timeout_sec = int(current_app.config.get('LIVENESS_TIMEOUT_SEC', 12))
    liveness_fail_open = bool(current_app.config.get('LIVENESS_FAIL_OPEN', True))

    baseline_center_x = None
    shift_ok = False
    motion_hits = 0
    prev_face_small = None
    liveness_passed = False
    saw_any_face = False
    consecutive_read_failures = 0
    failure_reason = 'face_unmatched'

    if not ensure_model_available():
        current_app.logger.error('No model available for verification; streaming without verification.')

    try:
        while True:
            if _consume_stop_request(verify_token):
                failure_reason = 'stopped'
                break
            success, frame = _read_frame_with_retry(cam)
            if not success:
                consecutive_read_failures += 1
                if consecutive_read_failures >= 8:
                    failure_reason = 'camera_read_failed'
                    break
                if (time.time() - start_time) > max_verify_sec:
                    break
                continue
            consecutive_read_failures = 0

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(gray, scaleFactor=1.3, minNeighbors=5)
            if len(faces) > 0:
                saw_any_face = True

            for (x, y, w, h) in faces:
                face = gray[y:y + h, x:x + w]
                face_prepared = _prepare_face_image(face)
                if face_prepared is None:
                    continue
                face_resized = face_prepared.flatten().reshape(1, -1)

                center_x = x + (w // 2)
                if baseline_center_x is None:
                    baseline_center_x = center_x
                if abs(center_x - baseline_center_x) >= liveness_shift_min_px:
                    shift_ok = True

                face_small = cv2.resize(face, (64, 64))
                if prev_face_small is not None:
                    motion = float(cv2.absdiff(face_small, prev_face_small).mean())
                    if liveness_motion_min <= motion <= liveness_motion_max:
                        motion_hits += 1
                    else:
                        motion_hits = max(0, motion_hits - 1)
                prev_face_small = face_small

                if shift_ok and motion_hits >= liveness_required_frames:
                    liveness_passed = True

                elapsed = time.time() - start_time
                if not liveness_passed:
                    if elapsed >= liveness_timeout_sec and liveness_fail_open:
                        liveness_passed = True
                    else:
                        challenge_text = 'Liveness: move head naturally'
                        if elapsed >= liveness_timeout_sec:
                            challenge_text = 'Liveness failed'
                        cv2.rectangle(frame, (x, y), (x + w, y + h), (255, 120, 0), 2)
                        cv2.putText(frame, challenge_text, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 120, 0), 2)
                        continue

                if _svm_model is not None and _label_encoder is not None:
                    try:
                        prob = None
                        lbph_conf = None

                        if _model_algorithm == 'lbph':
                            pred_class, lbph_conf = _svm_model.predict(face_prepared)
                            pred_class = int(pred_class)
                        else:
                            pred_class = _svm_model.predict(face_resized)[0]
                            if hasattr(_svm_model, 'predict_proba'):
                                try:
                                    prob = _svm_model.predict_proba(face_resized)[0].max()
                                except Exception:
                                    prob = None

                        pred_label = _label_encoder.inverse_transform([pred_class])[0]
                        pred_label_norm = normalize_label(pred_label)

                        pred_label_raw_norm = _normalize_username(pred_label)
                        pred_label_norm_norm = _normalize_username(pred_label_norm)

                        is_confident = False
                        if pred_label_raw_norm in expected_candidates or pred_label_norm_norm in expected_candidates:
                            if _model_algorithm == 'lbph':
                                lbph_max = float(_cfg('LBPH_CONFIDENCE_MAX', 75.0))
                                is_confident = lbph_conf is not None and float(lbph_conf) <= lbph_max
                            else:
                                is_confident = prob is None or prob >= prob_threshold

                        if is_confident:
                            consecutive_count += 1
                        else:
                            consecutive_count = max(0, consecutive_count - 1)

                        recent_matches.append(1 if is_confident else 0)
                        vote_hits = sum(recent_matches)

                        if consecutive_count >= consecutive_required or vote_hits >= vote_required:
                            verified = True
                            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
                            cv2.putText(frame, 'Matched', (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)
                            with _verification_lock:
                                _verification_results[verify_token] = {
                                    'matched': True,
                                    'liveness_passed': True,
                                    'reason': 'ok',
                                }
                            break

                        if _model_algorithm == 'lbph' and lbph_conf is not None:
                            label_text = f'{pred_label_norm} (c:{float(lbph_conf):.1f})'
                        else:
                            label_text = f'{pred_label_norm} ({prob:.2f})' if prob is not None else pred_label_norm
                        cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 0, 255), 2)
                        cv2.putText(frame, label_text, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
                    except Exception as exc:
                        current_app.logger.exception('Prediction error: %s', exc)
                else:
                    cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 0, 255), 2)
                    cv2.putText(frame, 'No model', (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)

            ok, buffer = cv2.imencode('.jpg', frame)
            if not ok:
                continue
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')

            if verified or (time.time() - start_time) > max_verify_sec:
                break
            time.sleep(0.05)
    finally:
        if not verified:
            if failure_reason not in ('camera_read_failed', 'stopped'):
                if not saw_any_face:
                    failure_reason = 'no_face_detected'
                elif not liveness_passed:
                    failure_reason = 'liveness_failed'
                else:
                    failure_reason = 'face_unmatched'
            with _verification_lock:
                _verification_results[verify_token] = {
                    'matched': False,
                    'liveness_passed': liveness_passed,
                    'reason': failure_reason,
                }
        _release_camera(verify_token, cam)
