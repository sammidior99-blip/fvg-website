"""升学问卷 is on 问卷星 (since 2026-12-25). The website's own questionnaire and its answers were deleted at the owner's request;
links and QR codes already sent out (/s/<code>/survey) now open the consultant's 问卷星 link."""
from django.http import HttpResponseRedirect
from django.views.decorators.http import require_GET

from .views import COOKIE, DAYS, find, wjx_url


@require_GET
def survey(request, code):
    c = find(code)
    r = HttpResponseRedirect(wjx_url(c) or "/")
    if c: r.set_cookie(COOKIE, c.code, max_age=DAYS * 86400, samesite="Lax", httponly=True, secure=request.is_secure())
    return r


def pdf(request, code):
    return HttpResponseRedirect(f"/s/{code}/survey")
