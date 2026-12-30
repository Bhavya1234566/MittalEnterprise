from flask import Blueprint, request, jsonify, current_app
from flask_bcrypt import Bcrypt
import os
import re
import secrets
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage

from models import db, User, PasswordReset


auth = Blueprint("auth", __name__)
bcrypt = Bcrypt()


# ==========================================
# SIGNUP
# ==========================================

@auth.route("/api/auth/signup", methods=["POST"])
def signup():

    data = request.get_json()

    if not data:
        return jsonify({
            "success": False,
            "message": "Invalid request."
        }), 400

    name = data.get("name", "").strip()
    email = data.get("email", "").strip().lower()
    phone = data.get("phone", "").strip()
    password = data.get("password", "")

    phone = data.get("phone", "").strip()
    if not name or not email or not phone or not password:
        return jsonify({"success": False, "message": "All fields are required."}), 400
    if len(name) < 2 or not re.fullmatch(r"[^\W\d_][\w .'-]{1,99}", name, re.UNICODE):
        return jsonify({"success": False, "message": "Please enter a valid full name."}), 400
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+", email):
        return jsonify({"success": False, "message": "Please enter a valid email address."}), 400
    if not re.fullmatch(r"[6-9][0-9]{9}", phone):
        return jsonify({"success": False, "message": "Enter a valid 10-digit Indian mobile number."}), 400
    if not re.fullmatch(r"(?=.*[a-z])(?=.*[A-Z])(?=.*[0-9])(?=.*[^A-Za-z0-9]).{8,}", password):
        return jsonify({"success": False, "message": "Password must be 8+ characters with uppercase, lowercase, number and special character."}), 400

    # Check existing email
    existing_user = User.query.filter_by(email=email).first()

    if existing_user:
        return jsonify({
            "success": False,
            "message": "An account with this email already exists."
        }), 409

    # Hash password
    hashed_password = bcrypt.generate_password_hash(
        password
    ).decode("utf-8")

    # Create user
    new_user = User(
        name=name,
        email=email,
        phone=phone,
        password=hashed_password
    )

    db.session.add(new_user)
    db.session.commit()

    return jsonify({
        "success": True,
        "message": "Account created successfully.",
        "user": {
            "id": new_user.id,
            "name": new_user.name,
            "email": new_user.email,
            "phone": new_user.phone
        }
    }), 201


# ==========================================
# LOGIN
# ==========================================

@auth.route("/api/auth/login", methods=["POST"])
def login():

    data = request.get_json()

    if not data:
        return jsonify({
            "success": False,
            "message": "Invalid request."
        }), 400

    email = data.get("email", "").strip().lower()
    password = data.get("password", "")

    if not email or not password:
        return jsonify({"success": False, "message": "Email and password are required."}), 400
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return jsonify({"success": False, "message": "Please enter a valid email address."}), 400

    # Find user
    user = User.query.filter_by(email=email).first()

    if not user:
        return jsonify({
            "success": False,
            "message": "Invalid email or password."
        }), 401

    # Check password
    if not bcrypt.check_password_hash(
        user.password,
        password
    ):
        return jsonify({
            "success": False,
            "message": "Invalid email or password."
        }), 401

    return jsonify({
        "success": True,
        "message": "Login successful.",
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "phone": user.phone
        }
    }), 200


# ==========================================
# FORGOT PASSWORD - EMAIL AN OTP
# ==========================================

OTP_SENT = "If this email is registered, an OTP has been sent. It is valid for 10 minutes."


def send_otp(to, otp):
    msg = EmailMessage()
    msg["Subject"] = "Your password reset OTP"
    msg["From"] = os.getenv("MAIL_USERNAME")
    msg["To"] = to
    msg.set_content(f"Your OTP is {otp}. It is valid for 10 minutes. If you did not ask for it, ignore this email.")
    with smtplib.SMTP(os.getenv("MAIL_SERVER") or "smtp.gmail.com", int(os.getenv("MAIL_PORT") or 587), timeout=10) as server:
        server.starttls()
        server.login(os.getenv("MAIL_USERNAME"), os.getenv("MAIL_PASSWORD"))
        server.send_message(msg)


@auth.route("/api/auth/forgot-password", methods=["POST"])
def forgot_password():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    if not email:
        return jsonify(success=False, message="Email address is required."), 400
    if not os.getenv("MAIL_USERNAME") or not os.getenv("MAIL_PASSWORD"):
        return jsonify(success=False, message="Email is not set up. Add MAIL_USERNAME and MAIL_PASSWORD in Backend/.env."), 503

    user = User.query.filter_by(email=email).first()
    if user:
        row = db.session.get(PasswordReset, user.id)
        # Wait 60 seconds before sending another OTP
        if not row or datetime.utcnow() - row.sent_at >= timedelta(seconds=60):
            otp = f"{secrets.randbelow(1000000):06d}"
            try:
                send_otp(user.email, otp)
            except Exception:
                current_app.logger.exception("OTP email could not be sent")
                return jsonify(success=False, message="Could not send the email. Please try again."), 502
            if not row:
                row = PasswordReset(user_id=user.id)
                db.session.add(row)
            row.otp_hash = bcrypt.generate_password_hash(otp).decode("utf-8")
            row.attempts = 0
            row.sent_at = datetime.utcnow()
            db.session.commit()

    return jsonify(success=True, message=OTP_SENT)


# ==========================================
# RESET PASSWORD WITH OTP
# ==========================================

@auth.route("/api/auth/reset-password", methods=["POST"])
def reset_password():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    otp = (data.get("otp") or "").strip()
    new_password = data.get("password") or ""
    confirm_password = data.get("confirmPassword") or ""

    if not email or not otp or not new_password or not confirm_password:
        return jsonify(success=False, message="All fields are required."), 400
    if new_password != confirm_password:
        return jsonify(success=False, message="Passwords do not match."), 400
    if not re.fullmatch(r"(?=.*[a-z])(?=.*[A-Z])(?=.*[0-9])(?=.*[^A-Za-z0-9]).{8,}", new_password):
        return jsonify(success=False, message="Password must be 8+ characters with uppercase, lowercase, number and special character."), 400

    user = User.query.filter_by(email=email).first()
    row = db.session.get(PasswordReset, user.id) if user else None
    if not row or datetime.utcnow() - row.sent_at > timedelta(minutes=10) or row.attempts >= 5:
        return jsonify(success=False, message="Invalid or expired OTP. Request a new one."), 400
    if not bcrypt.check_password_hash(row.otp_hash, otp):
        row.attempts += 1
        db.session.commit()
        return jsonify(success=False, message="Invalid or expired OTP. Request a new one."), 400

    user.password = bcrypt.generate_password_hash(new_password).decode("utf-8")
    db.session.delete(row)
    db.session.commit()
    return jsonify(success=True, message="Password updated successfully.")
