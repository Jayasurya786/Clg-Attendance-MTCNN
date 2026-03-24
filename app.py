import os
from flask import Flask

from auth.admin_auth import ensure_bootstrap_admin
from auth.security import init_security
from ml.face_service import load_model_and_encoder
from routes.web import web_bp
from services.config import load_settings
from services.error_handlers import register_error_handlers
from services.logging_config import configure_logging


BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def create_app():
    app = Flask(__name__)
    settings = load_settings(BASE_DIR)
    app.config.update(settings)
    app.secret_key = app.config['APP_SECRET_KEY']

    configure_logging(app)
    init_security(app)
    register_error_handlers(app)

    app.register_blueprint(web_bp)

    with app.app_context():
        load_model_and_encoder()
        ensure_bootstrap_admin()

    return app


app = create_app()


if __name__ == '__main__':
    app.logger.info('Starting Face Auth app (MAX_IMAGES_PER_PERSON=%d)...', app.config['MAX_IMAGES_PER_PERSON'])
    app.run(debug=True)
