from .auth.routes import bp as auth_bp
from .listings.routes import bp as listings_bp
from .rentals.routes import bp as rentals_bp
from .payments.routes import payments_bp
from .dashboard.routes import bp as dashboard_bp
from .mechanics.routes import bp as mechanics_bp
from .notifications.routes import bp as notifications_bp
from .whatsapp.routes import whatsapp_bp
from .recoverai.routes import recoverai_bp


def register_blueprints(app):
    app.register_blueprint(auth_bp)
    app.register_blueprint(listings_bp)
    app.register_blueprint(rentals_bp)
    app.register_blueprint(payments_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(mechanics_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(whatsapp_bp)
    app.register_blueprint(recoverai_bp)
