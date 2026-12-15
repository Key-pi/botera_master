from django.urls import path

from apps.schedule import views

app_name = "schedule"

urlpatterns = [
    path("", views.calendar, name="calendar"),
    path("conflicts/", views.conflict_list, name="conflicts"),
    path("day/", views.team_day, name="team_day"),
    path("masters/", views.masters, name="masters"),
    path("masters/<uuid:master_id>/", views.master_detail, name="master_detail"),
]
