"""
Ergbook — Feedback blueprint.
Handles the feedback modal form submission and sends email via Flask-Mail.
"""

from flask import Blueprint, abort, request, jsonify, current_app
from flask_mail import Message
from app import mail

feedback_bp = Blueprint("feedback", __name__, url_prefix="/feedback")



@feedback_bp.route("/submit", methods=["POST"])
def submit():
    recipient = current_app.config.get("FEEDBACK_EMAIL")
    if not recipient:
        abort(404)   # feedback is switched off unless FEEDBACK_EMAIL is set in .env

    # Length caps keep a single submission from producing an oversized
    # email; header-bound fields (category/name go into the Subject) also
    # get newlines stripped so they can't break the header.
    def _one_line(value, limit):
        return " ".join(value.split())[:limit]

    category = _one_line(request.form.get("category", "General"), 40) or "General"
    name     = _one_line(request.form.get("name", ""), 80) or "Anonymous"
    message  = request.form.get("message", "").strip()[:5000]
    page     = _one_line(request.form.get("page", "Unknown"), 200)

    if not message:
        return jsonify({"ok": False, "error": "Message is required."}), 400

    subject = f"[{current_app.config["APP_NAME"]} Feedback] {category} — from: {name}"

    body = f"""{current_app.config["APP_NAME"]} feedback
=================
Category : {category}
From     : {name}
Page     : {page}

Message
-------
{message}
"""

    try:
        msg = Message(
            subject=subject,
            recipients=[recipient],
            body=body,
        )
        mail.send(msg)
        return jsonify({"ok": True})
    except Exception as e:
        current_app.logger.error(f"Feedback email failed: {e}")
        return jsonify({"ok": False, "error": "Failed to send. Please try again."}), 500
