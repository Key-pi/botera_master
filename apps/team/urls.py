from django.urls import path

from apps.team import views

app_name = "team"

urlpatterns = [
    path("", views.team, name="team"),
    path("members/<uuid:member_id>/", views.member_detail, name="member_detail"),
    path("roles/new/", views.role_detail, name="role_new"),
    path("roles/<uuid:role_id>/", views.role_detail, name="role_detail"),
]
