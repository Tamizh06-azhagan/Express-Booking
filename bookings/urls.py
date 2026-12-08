
from django.urls import path

from .views import (
    ConfirmBookingAPI,
    DriverBookingRequestsAPI,
    DriverBookingResponseAPI,
    CustomerBookingHistoryAPI,
    CustomerReviewAPI,
    DriverAcceptedBookingsAPI,
)

urlpatterns = [
    path('confirm/', ConfirmBookingAPI.as_view(), name='confirm-booking'),

    path('driver/requests/', DriverBookingRequestsAPI.as_view(), name='driver-booking-requests'),

    path('driver/accepted/', DriverAcceptedBookingsAPI.as_view(), name='driver-accepted-bookings'),

    path('driver/respond/<int:booking_id>/', DriverBookingResponseAPI.as_view(), name='driver-booking-response'),

    path('customer/history/', CustomerBookingHistoryAPI.as_view(), name='customer-booking-history'),

    path('customer/review/', CustomerReviewAPI.as_view(), name='customer-review'),
]
