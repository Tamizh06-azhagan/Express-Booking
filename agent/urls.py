
from django.urls import path

from .views import (
    DriverAvailabilityAPI,
    SuggestDriversAPI,
    AgentChatAPI,
    RoutePreviewAPI
)

urlpatterns = [
    path(
        'check-availability/',
        DriverAvailabilityAPI.as_view(),
        name='check-driver-availability'
    ),

    path(
        'suggest-drivers/',
        SuggestDriversAPI.as_view(),
        name='suggest-drivers'
    ),

    path(
        'chat/',
        AgentChatAPI.as_view(),
        name='agent-chat'
    ),

    path(
        'route-preview/',
        RoutePreviewAPI.as_view(),
        name='route-preview'
    ),
]
