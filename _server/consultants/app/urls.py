from django.urls import path, re_path

from . import booking, security_views, survey, views

urlpatterns = [
    re_path(r"^s/(?P<code>[A-Za-z0-9-]+)/?$", views.go, name="consultant-go"),
    re_path(r"^s/(?P<code>[A-Za-z0-9-]+)/(?P<kind>link|whatsapp|survey)-qr\.png$", views.qr, name="consultant-qr"),
    re_path(r"^s/(?P<code>[A-Za-z0-9-]+)/survey/?$", survey.survey, name="consultant-survey"),
    re_path(r"^s/(?P<code>[A-Za-z0-9-]+)/survey/pdf$", survey.pdf, name="consultant-survey-pdf"),
    path("admin/2fa/", security_views.setup, name="two-factor-setup"),
    path("admin/2fa/verify/", security_views.verify, name="two-factor-verify"),
    path("api/consultant.json", views.api, name="consultant-api"),
    path("api/booking", booking.booking, name="consultant-booking"),
]
