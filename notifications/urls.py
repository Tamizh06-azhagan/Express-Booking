
from django.urls import path

from .views import (
    CustomerNotificationsAPI,
    MarkNotificationReadAPI
)

urlpatterns = [
    path(
        'customer/',
        CustomerNotificationsAPI.as_view(),
        name='customer-notifications'
    ),
    path(
        'customer/<int:notification_id>/read/',
        MarkNotificationReadAPI.as_view(),
        name='mark-notification-read'
    ),
]
