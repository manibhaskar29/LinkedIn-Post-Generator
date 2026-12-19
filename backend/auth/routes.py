import re
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from db.mongodb import database
from auth.utils import hash_password, create_access_token, verify_password
from auth.otp_store import generate_otp, store_otp, verify_otp, can_resend_otp, delete_otp
from utils.email_service import send_otp_email, send_password_reset_otp_email

router = APIRouter(prefix="/auth", tags=["Auth"])


def _email_query(email: str) -> dict:
    """Case-insensitive exact match for email lookup"""
    return {"email": {"$regex": f"^{re.escape(email.strip())}$", "$options": "i"}}


# Request models
class SendOTPRequest(BaseModel):
    email: str
    password: str


class VerifyOTPRequest(BaseModel):
    email: str
    otp: str
    password: str


class ForgotPasswordSendOTPRequest(BaseModel):
    email: str


class ForgotPasswordResetRequest(BaseModel):
    email: str
    otp: str
    new_password: str


@router.post("/register/send-otp")
async def send_registration_otp(request: SendOTPRequest):
    """Step 1: Send OTP to email for registration"""
    try:
        email = request.email.strip().lower()
        # Check if user already exists
        existing_user = await database.users.find_one(_email_query(email))
        if existing_user:
            raise HTTPException(status_code=400, detail="Email already registered")

        # Validate password length
        if len(request.password) < 6:
            raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

        # Check rate limiting
        can_send, message = can_resend_otp(email)
        if not can_send:
            raise HTTPException(status_code=429, detail=message)

        # Generate and store OTP
        otp = generate_otp()
        store_otp(email, otp)

        # Send OTP via email
        email_sent = send_otp_email(email, otp)

        if not email_sent:
            raise HTTPException(status_code=500, detail="Failed to send OTP email. Please try again.")

        return {
            "message": "OTP sent to your email",
            "email": email,
            "expires_in_minutes": 5
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error sending OTP: {str(e)}")


@router.post("/register/verify-otp")
async def verify_registration_otp(request: VerifyOTPRequest):
    """Step 2: Verify OTP and create account"""
    try:
        email = request.email.strip().lower()
        # Check if user already exists (double-check)
        existing_user = await database.users.find_one(_email_query(email))
        if existing_user:
            raise HTTPException(status_code=400, detail="Email already registered")

        # Verify OTP
        is_valid, message = verify_otp(email, request.otp.strip())

        if not is_valid:
            raise HTTPException(status_code=400, detail=message)

        # Create user account
        hashed_password = hash_password(request.password)
        new_user = {
            "email": email,
            "password": hashed_password,
            "email_verified": True
        }
        await database.users.insert_one(new_user)

        # Generate access token
        access_token = create_access_token(data={"email": email})

        return {
            "message": "Account created successfully",
            "access_token": access_token,
            "token_type": "bearer",
            "email": email
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error creating account: {str(e)}")


@router.post("/signup")
async def signup(email: str, password: str):
    """Legacy registration endpoint (without OTP)"""
    normalized_email = email.strip().lower()
    user = await database.users.find_one(_email_query(normalized_email))
    if user:
        raise HTTPException(status_code=400, detail="User already exists")
    hashed_password = hash_password(password)
    new_user = {"email": normalized_email, "password": hashed_password}
    await database.users.insert_one(new_user)
    return {"message": "User created successfully"} 

@router.post("/login")
async def login(email: str, password: str):
    trimmed_email = email.strip()
    user = await database.users.find_one(_email_query(trimmed_email))
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not verify_password(password, user["password"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    # Preserve the stored email value so existing user-linked records remain matched
    access_token = create_access_token(data={"email": user["email"]})
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/forgot-password/send-otp")
async def send_forgot_password_otp(request: ForgotPasswordSendOTPRequest):
    """Step 1: Send password reset OTP to email"""
    try:
        email = request.email.strip()
        if not email:
            raise HTTPException(status_code=400, detail="Email is required")

        can_send, message = can_resend_otp(email, purpose="reset")
        if not can_send:
            raise HTTPException(status_code=429, detail=message)

        user = await database.users.find_one(_email_query(email))
        if user:
            otp = generate_otp()
            store_otp(email, otp, purpose="reset")
            email_sent = send_password_reset_otp_email(email, otp)
            if not email_sent:
                delete_otp(email, purpose="reset")
                raise HTTPException(status_code=500, detail="Failed to send reset OTP email. Please try again.")

        # Return generic message to prevent email enumeration
        return {
            "message": "If an account exists with this email, a reset OTP has been sent.",
            "email": email,
            "expires_in_minutes": 5
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error sending reset OTP: {str(e)}")


@router.post("/forgot-password/reset")
async def reset_password(request: ForgotPasswordResetRequest):
    """Step 2: Verify reset OTP and update password"""
    try:
        email = request.email.strip()
        otp = request.otp.strip()

        if len(request.new_password) < 6:
            raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

        is_valid, message = verify_otp(email, otp, purpose="reset")
        if not is_valid:
            raise HTTPException(status_code=400, detail=message)

        user = await database.users.find_one(_email_query(email))
        if not user:
            raise HTTPException(status_code=400, detail="Invalid or expired OTP")

        hashed_password = hash_password(request.new_password)
        await database.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"password": hashed_password}}
        )

        return {"message": "Password reset successfully. Please sign in with your new password."}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error resetting password: {str(e)}")
