from cryptography.fernet import Fernet
from functools import lru_cache
from app.config import settings


@lru_cache
def get_cipher():

    return Fernet(
        settings().session_encryption_key.encode()
    )


def encrypt_token(token: str):

    cipher = get_cipher()

    return cipher.encrypt(token.encode()).decode()


def decrypt_token(token: str):

    cipher = get_cipher()

    return cipher.decrypt(token.encode()).decode()