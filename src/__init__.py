from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

import cloudinary
from flask import Flask
from flask_babel import Babel
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
Babel(app, default_locale="vi")
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or os.urandom(32)

app.config["SQLALCHEMY_DATABASE_URI"] = os.getenv(
    "DATABASE_URL",
    "mysql+mysqlconnector://root:root@localhost/spadb?charset=utf8mb4",
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["PAGE_SIZE"] = 12

BASE_DIR = Path(__file__).resolve().parents[1]
CURR_TZ = timezone(timedelta(hours=7))


def time_now():
    return datetime.now(CURR_TZ).replace(tzinfo=None)


# Cloudinary reads CLOUDINARY_URL from the environment.
db = SQLAlchemy(app=app)
login_manager = LoginManager(app=app)
login_manager.login_view = "login"

from src import models
from src.routes import main
from src.routes import admin
from src.routes import dichVu
from src.routes import datLich
from src.routes import hoaDon, workspace, exports
