import secrets
import time

from app.redis_client import get_redis
from app.security.token_encryption import encrypt_token


class SessionRepository:

    def validate_session( self,session_id: str,user_id: str, origin_jti: str):

        session = self.get_session(session_id)

        if not session:
            return False

        if session.get("status") != "active":
            return False

        if int(session["expires_at"]) <= int(time.time()):
            return False

        if session.get("user_id") != user_id:
            return False

        if session.get("origin_jti") != origin_jti:
            return False

        return True

    def create_session(self, user_id: str, origin_jti: str, refresh_token: str):

        if r := get_redis() is None:
            raise RuntimeError("Redis client is not available")
        r = get_redis()

        session_id = secrets.token_urlsafe(32)

        key = f"session:{session_id}"

        now = int(time.time())

        ttl = 7 * 24 * 60 * 60

        encrypted_token = encrypt_token(refresh_token)

        with r.pipeline(transaction=True) as pipe:

            pipe.hset(key, mapping={
                "user_id": user_id,
                "origin_jti": origin_jti,
                "refresh_token": encrypted_token,
                "status": "active",
                "created_at": now,
                "expires_at": now + ttl
            })

            pipe.expire(key, ttl)

            pipe.execute()

        return session_id
    
    
    def get_session(self, session_id: str):

        r = get_redis()

        key = f"session:{session_id}"

        session = r.hgetall(key)

        return session
    

    def delete_session(self, session_id: str):

        r = get_redis()

        key = f"session:{session_id}"

        return r.delete(key)