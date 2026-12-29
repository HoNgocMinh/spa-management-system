"""Nghiệp vụ xác thực, đăng ký tài khoản và đổi ảnh đại diện."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional

import cloudinary.uploader
from werkzeug.security import check_password_hash, generate_password_hash

from src import db
from src.models import TaiKhoan

ALLOWED_AVATAR_EXTS = {".png", ".jpg", ".webp", ".jpeg"}


def hash_md5(password: str) -> str:
    return hashlib.md5(password.strip().encode("utf-8")).hexdigest()


def authenticate(username: str, password: str) -> Optional[TaiKhoan]:
    """Xác thực đăng nhập; hỗ trợ tài khoản MD5 cũ (32 ký tự) và tự nâng cấp sang Werkzeug hash."""
    if not username or not password:
        return None
    user = db.session.scalar(db.select(TaiKhoan).where(TaiKhoan.username == username.strip()))
    if not user:
        return None
    password = password.strip()
    if len(user.password_hash) == 32:
        if user.password_hash != hash_md5(password):
            return None
        user.password_hash = generate_password_hash(password)
        db.session.commit()
        return user
    return user if check_password_hash(user.password_hash, password) else None


def get_user_by_id(user_id: int) -> Optional[TaiKhoan]:
    return db.session.get(TaiKhoan, int(user_id))


def check_existing_username(username: str) -> Optional[TaiKhoan]:
    if not username:
        return None
    return db.session.scalar(db.select(TaiKhoan).where(TaiKhoan.username == username.strip()))


def add_user(name: str, username: str, password: str, avatar=None) -> TaiKhoan:
    user = TaiKhoan(
        name=name.strip(),
        username=username.strip(),
        password_hash=generate_password_hash(password.strip()),
    )
    if avatar and getattr(avatar, "filename", ""):
        result = cloudinary.uploader.upload(avatar)
        user.avatar = result["secure_url"]

    db.session.add(user)
    db.session.commit()
    return user


def doi_avatar(user_id: int, avatar_file) -> str:
    """Kiểm tra định dạng ảnh, upload Cloudinary và cập nhật avatar cho tài khoản."""
    if not avatar_file or not avatar_file.filename:
        raise ValueError("Vui lòng chọn file ảnh.")

    file_ext = Path(avatar_file.filename).suffix.lower()
    if file_ext not in ALLOWED_AVATAR_EXTS:
        raise ValueError("Không hỗ trợ định dạng tệp.")

    user = get_user_by_id(user_id)
    if user is None:
        raise ValueError("Không tìm thấy tài khoản")

    result = cloudinary.uploader.upload(avatar_file)
    user.avatar = result["secure_url"]
    db.session.commit()
    return user.avatar
