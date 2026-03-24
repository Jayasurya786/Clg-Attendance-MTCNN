from flask import request, jsonify
from werkzeug.exceptions import HTTPException


def wants_json_response():
    if request.is_json:
        return True
    if request.path.startswith('/chatbot'):
        return True
    best = request.accept_mimetypes.best
    return best == 'application/json'


def register_error_handlers(app):
    @app.errorhandler(HTTPException)
    def handle_http_exception(error):
        app.logger.warning('HTTP error %s: %s', error.code, error.description)
        if wants_json_response():
            return jsonify({'error': error.description, 'status': error.code}), error.code
        return f'{error.code} - {error.description}', error.code

    @app.errorhandler(Exception)
    def handle_unexpected_exception(error):
        app.logger.exception('Unhandled exception: %s', error)
        if wants_json_response():
            return jsonify({'error': 'Internal server error', 'status': 500}), 500
        return '500 - Internal server error', 500
