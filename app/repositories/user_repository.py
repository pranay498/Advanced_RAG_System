from app.db import connection
from app.redis_client import get_redis


class UserRepository:

    def save_user(self, user_id: str, name: str, email: str,email_verified: bool):

        with connection() as conn:

            conn.execute(
                """
                INSERT INTO users (
                    auth_subject,
                    name,
                    email,
                    email_verified
                )
                VALUES (%s, %s, %s, %s)

                ON CONFLICT (auth_subject)
                DO UPDATE SET
                    name = EXCLUDED.name,
                    email = EXCLUDED.email,
                    email_verified = EXCLUDED.email_verified
                """,
                (user_id, name, email, email_verified)
            )


    def cache_user(self, user_id: str, details: dict):

        r = get_redis()

        key = f"user:{user_id}"

        with r.pipeline(transaction=True) as pipe:

            pipe.hset(key, mapping=details)

            pipe.expire(key, 1800)

            pipe.execute()
    


    def get_user(self, user_id: str):

        r = get_redis()

        key = f"user:{user_id}"

        user = r.hgetall(key)

        if user:
            return user

        with connection() as conn:

            user = conn.execute(
                """
                SELECT auth_subject, name, email, email_verified
                FROM users
                WHERE auth_subject = %s
                """,
                (user_id,)
            ).fetchone()

        if not user:
            return None

        details = {
            "name": user["name"] or "",
            "email": user["email"] or "",
            "email_verified": str(user["email_verified"]).lower()
        }

        self.cache_user(user_id, details)

        return details