import os

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager

app = Flask(__name__)
app.config["SECRET_KEY"] = "mOFbTKUsDHpIN6HtxKJpNGnGW8rgsolObbLX9x+ITZo="

app.config["SQLALCHEMY_DATABASE_URI"] = "mysql+mysqlconnector://root:root@localhost/spadb?charset=utf8mb4"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config['PAGE_SIZE'] = 12

db = SQLAlchemy(app=app)
login_manager = LoginManager(app=app)

from src import models
from src.routes import main
from src.routes import admin
from src.routes import dichVu
from src.routes import datLich
from src.routes import hoaDon
