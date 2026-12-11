from django.urls import path

from . import views

app_name = "accounts"

# Mounted under /api/ by config/urls.py.
urlpatterns = [
    path("auth/register/", views.RegisterPassengerView.as_view(), name="register"),
    path("auth/register-driver/", views.RegisterDriverView.as_view(), name="register-driver"),
    path("auth/token/", views.LoginView.as_view(), name="login"),
    path("auth/token/refresh/", views.RefreshTokenView.as_view(), name="token-refresh"),
    path("auth/logout/", views.LogoutView.as_view(), name="logout"),
    path("auth/password/change/", views.PasswordChangeView.as_view(), name="password-change"),
    path("me/", views.MeView.as_view(), name="me"),
]
