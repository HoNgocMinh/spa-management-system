from flask_admin import Admin, AdminIndexView, expose, BaseView
from flask import redirect
from src import app, db
from flask_login import logout_user, current_user

class MyAdminIndexView(AdminIndexView):
    @expose("/")
    def index(self):
        return self.render('admin/index.html')
    
class AuthenticatedView(BaseView):
    def is_accessible(self) -> bool:
        return current_user.is_authenticated
    
admin = Admin(app=app, name="Spa Admin Panel", index_view=MyAdminIndexView())
