import os
from passlib.hash import argon2
from jose import jwt, JWTError
import datetime

SECRET_KEY = os.getenv('JWT_SECRET', 'dev-secret-change-me')
ALGORITHM = 'HS256'
ACCESS_TOKEN_EXPIRE_SECONDS = int(os.getenv('ACCESS_TOKEN_EXPIRE_SECONDS', '3600'))

def hash_password(password: str) -> str:
    if isinstance(password, bytes):
        password = password.decode('utf-8', errors='ignore')
    return argon2.hash(password)

def verify_password(plain: str, hashed: str) -> bool:
    try:
        return argon2.verify(plain, hashed)
    except Exception:
        return False

def create_access_token(data: dict, expires_delta: int | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.datetime.utcnow() + datetime.timedelta(seconds=(expires_delta or ACCESS_TOKEN_EXPIRE_SECONDS))
    to_encode.update({'exp': expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_access_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        raise