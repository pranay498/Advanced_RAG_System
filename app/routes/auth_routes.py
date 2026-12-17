from fastapi import APIRouter, Cookie, HTTPException, Response
from pydantic import BaseModel, Field
from botocore.exceptions import ClientError, BotoCoreError
from app.aws import client
from app.config import settings
from app.repositories.session_repository import SessionRepository
from app.repositories.user_repository import UserRepository
from app.auth import verify_token,verify_id_token
from app.security.token_encryption import decrypt_token


router = APIRouter(
    prefix="/api/auth",
    tags=["Authentication"]
)

user_repository = UserRepository()
session_repository = SessionRepository()



class Signup(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=256)

class Verify(BaseModel):
    email: str
    code: str = Field(min_length=6, max_length=6)

class ResendOTP(BaseModel):
    email: str

class Signin(BaseModel):
    email: str
    password: str

class RefreshToken(BaseModel):
    refresh_token: str

class Logout(BaseModel):
    refresh_token: str

@router.post("/signup", status_code=201)
def signup(body: Signup):

    cognito = client("cognito-idp")

    try:

        response = cognito.sign_up(
            ClientId=settings().cognito_app_client_id,
            Username=body.email,
            Password=body.password,
            UserAttributes=[
                {
                    "Name": "email",
                    "Value": body.email
                },
                {
                    "Name": "name",
                    "Value": body.name
                }
            ]
        )

        return {
            "message": "Signup successful",
            "user_sub": response["UserSub"],
            "confirmed": response["UserConfirmed"]
        }

    except ClientError as exc:

        code = exc.response["Error"]["Code"]

        if code == "UsernameExistsException":
            raise HTTPException(
                status_code=409,
                detail="Unable to register with these details"
            )

        if code == "InvalidPasswordException":
            raise HTTPException(
                status_code=400,
                detail="Password does not meet requirements"
            )

        if code == "InvalidParameterException":
            raise HTTPException(
                status_code=400,
                detail="Invalid signup details"
            )

        if code in {
            "TooManyRequestsException",
            "LimitExceededException"
        }:
            raise HTTPException(
                status_code=429,
                detail="Please try again later"
            )

        raise HTTPException(
            status_code=502,
            detail="Signup service unavailable"
        )

    except BotoCoreError:
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to Cognito"
        )
    
@router.post("/verify")
def verify(body: Verify):

    try:

        cognito = client("cognito-idp")

        cognito.confirm_sign_up(
            ClientId=settings().cognito_app_client_id,
            Username=body.email,
            ConfirmationCode=body.code
        )

        return {
            "message": "Email verified successfully",
            "verified": True
        }

    except ClientError as exc:

        code = exc.response["Error"]["Code"]

        if code == "CodeMismatchException":
            raise HTTPException(
                status_code=400,
                detail="Invalid OTP"
            )

        if code == "ExpiredCodeException":
            raise HTTPException(
                status_code=400,
                detail="OTP has expired"
            )

        if code in {
            "UserNotFoundException",
            "NotAuthorizedException"
        }:
            raise HTTPException(
                status_code=400,
                detail="Unable to verify account"
            )

        if code in {
            "TooManyRequestsException",
            "TooManyFailedAttemptsException",
            "LimitExceededException"
        }:
            raise HTTPException(
                status_code=429,
                detail="Please try again later"
            )

        raise HTTPException(
            status_code=502,
            detail="Verification failed"
        )

    except BotoCoreError:
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to Cognito"
        )
    
@router.post("/resend-otp")
def resend_otp(body: ResendOTP):

    try:
        cognito = client("cognito-idp")

        cognito.resend_confirmation_code(
            ClientId=settings().cognito_app_client_id,
            Username=body.email
        )

        return {
            "message": "Verification code sent successfully"
        }

    except ClientError as exc:

        code = exc.response["Error"]["Code"]

        if code in {
            "TooManyRequestsException",
            "LimitExceededException"
        }:
            raise HTTPException(
                status_code=429,
                detail="Please try again later"
            )

        if code in {
            "UserNotFoundException",
            "NotAuthorizedException",
            "InvalidParameterException"
        }:
            raise HTTPException(
                status_code=400,
                detail="Unable to resend verification code"
            )

        raise HTTPException(
            status_code=502,
            detail="Failed to resend OTP"
        )

    except BotoCoreError:
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to Cognito"
        )
    
@router.post("/signin")
def signin(body: Signin, response: Response):

    try:
        cognito = client("cognito-idp")

        result = cognito.initiate_auth(
            ClientId=settings().cognito_app_client_id,
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={
                "USERNAME": body.email,
                "PASSWORD": body.password
            }
        )

        if "ChallengeName" in result:
            return {
                "challenge": result["ChallengeName"],
                "session": result.get("Session")
            }

        tokens = result["AuthenticationResult"]

        access_token = tokens["AccessToken"]
        id_token = tokens["IdToken"]
        refresh_token = tokens.get("RefreshToken")

        # 1. Verify identity
        user_id = verify_token(access_token)

        id_claims = verify_id_token(id_token)

        if user_id != id_claims["sub"]:
            raise HTTPException(
                status_code=401,
                detail="Token identity mismatch"
            )

        origin_jti = id_claims.get("origin_jti")

        if not origin_jti or not refresh_token:
            raise HTTPException(
                status_code=502,
                detail="Session tokens unavailable"
            )

        # 2. Extract user details
        name = id_claims.get("name", "")
        email = id_claims["email"]
        email_verified = id_claims.get("email_verified", False)

        # 3. Save user in PostgreSQL
        user_repository.save_user(
            user_id,
            name,
            email,
            email_verified
        )

        # 4. Cache user profile in Redis
        user_repository.cache_user(
            user_id,
            {
                "name": name,
                "email": email,
                "email_verified": str(email_verified).lower()
            }
        )

        # 5. Create Redis session
        session_id = session_repository.create_session(
            user_id,
            origin_jti,
            refresh_token
        )

        # 6. Set HttpOnly session cookie
        response.set_cookie(
            key="session_id",
            value=session_id,
            httponly=True,
            secure=True,
            samesite="lax",
            max_age=7 * 24 * 60 * 60,
            path="/"
        )

        return {
            "message": "Signin successful",
            "access_token": access_token,
            "expires_in": tokens["ExpiresIn"],
            "token_type": tokens["TokenType"]
        }

    except ClientError as exc:
        code = exc.response["Error"]["Code"]

        if code in {"NotAuthorizedException", "UserNotFoundException"}:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )

        if code == "UserNotConfirmedException":
            raise HTTPException(
                status_code=403,
                detail="Please verify your email"
            )

        if code == "TooManyRequestsException":
            raise HTTPException(
                status_code=429,
                detail="Please try again later"
            )

        raise HTTPException(status_code=502, detail="Signin failed")

    except BotoCoreError:
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to Cognito"
        )

@router.post("/refresh")
def refresh_token(
    session_id: str | None = Cookie(default=None)
):

    if not session_id:
        raise HTTPException(
            status_code=401,
            detail="Session required"
        )

    session = session_repository.get_session(session_id)

    if not session:
        raise HTTPException(
            status_code=401,
            detail="Session expired or invalid"
        )

    if session.get("status") != "active":
        raise HTTPException(
            status_code=401,
            detail="Session revoked"
        )

    import time

    if int(session["expires_at"]) <= int(time.time()):
        raise HTTPException(
            status_code=401,
            detail="Session expired"
        )

    encrypted_token = session["refresh_token"]

    refresh_token_value = decrypt_token(encrypted_token)

    cognito = client("cognito-idp")

    try:
        result = cognito.initiate_auth(
            ClientId=settings().cognito_app_client_id,
            AuthFlow="REFRESH_TOKEN_AUTH",
            AuthParameters={
                "REFRESH_TOKEN": refresh_token_value
            }
        )

    except ClientError as exc:
        code = exc.response["Error"]["Code"]

        if code in {
            "NotAuthorizedException",
            "InvalidParameterException"
        }:
            raise HTTPException(
                status_code=401,
                detail="Refresh token invalid or expired"
            ) from None

        raise HTTPException(
            status_code=502,
            detail="Unable to refresh token"
        ) from None

    tokens = result["AuthenticationResult"]

    return {
        "access_token": tokens["AccessToken"],
        "expires_in": tokens["ExpiresIn"],
        "token_type": tokens["TokenType"]
    }

@router.post("/logout")
def logout(body: Logout):

    try:
        cognito = client("cognito-idp")

        cognito.revoke_token(
            Token=body.refresh_token,
            ClientId=settings().cognito_app_client_id
        )

        return {
            "message": "Logout successful"
        }

    except ClientError as exc:

        code = exc.response["Error"]["Code"]

        if code == "TooManyRequestsException":
            raise HTTPException(
                status_code=429,
                detail="Please try again later"
            )

        raise HTTPException(
            status_code=502,
            detail="Logout failed"
        )

    except BotoCoreError:
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to Cognito"
        )