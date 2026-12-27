 # -*- coding: utf-8 -*-
"""
POINT D'ENTRÉE PRINCIPAL FLASK — UNASMOH CAP-HAÏTIEN
Assemble l'application web et enregistre les modules fonctionnels (RF1–RF16, RG1–RG9).
"""

import os
from flask import Flask, jsonify
from werkzeug.middleware.proxy_fix import ProxyFix

from database import DB_PATH, get_connection, init_db
from modules import register_modules
from modules.regles_gestion import (  # noqa: F401 (compatibilité imports directs)
    ALLOWED_ROLES,
    EMAIL_PATTERN,
    NAME_PATTERN,
    calculer_frais_programme,
    db,
    get_parametres,
    recalculer_moyenne_cours_et_semestre,
    recalculer_statut_dossier,
)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
app.config["JSON_AS_ASCII"] = False
app.config["DB_PATH"] = DB_PATH
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.secret_key = os.environ.get("SECRET_KEY", "unasmoh-cap-haitien-secret-2026")

init_db(app.config["DB_PATH"])
register_modules(app)


@app.get("/health")
def health_check():
    """Point de contrôle santé pour Render (vérifie l'accès base de données)."""
    conn = get_connection(app.config["DB_PATH"])
    try:
        conn.execute("SELECT 1").fetchone()
        return jsonify({"status": "ok"}), 200
    except Exception as exc:
        return jsonify({"status": "error", "detail": str(exc)}), 500
    finally:
        conn.close()


if __name__ == "__main__":
    init_db(app.config["DB_PATH"])
    port = int(os.environ.get("PORT", 5050))
    host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    debug = os.environ.get("FLASK_DEBUG", "1") == "1" and not os.environ.get("PORT")
    print(f"Serveur UNASMOH Cap-Haïtien démarré sur http://{host}:{port}")
    app.run(host=host, port=port, debug=debug)
