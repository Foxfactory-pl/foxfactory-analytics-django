from django.http import HttpResponse
from django.urls import path

from foxfactory_analytics import tracked


@tracked("signup", props=lambda request, response: {"plan": request.GET.get("plan", "free")})
def signup(request):
    return HttpResponse("ok", status=int(request.GET.get("status", 200)))


urlpatterns = [path("signup/", signup)]
