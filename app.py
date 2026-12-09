from backend.app import app, create_app

__all__ = ["app", "create_app"]


if __name__ == "__main__":
    import os

    port = int(os.environ.get("PORT", 5000))
    app.run(debug=True, host="0.0.0.0", port=port)
