from django.urls import path
from . import views

urlpatterns = [
    path('onboarding/', views.driver_onboarding, name='driver-onboarding'),
    path('api/onboarding/', views.DriverOnboardingAPI.as_view(), name='driver-onboarding-api'),
    path('dashboard/', views.driver_dashboard, name='driver-dashboard'),
    path('accepted-bookings/', views.accepted_bookings, name='accepted-bookings'),
    path('api/profile/', views.DriverProfileAPI.as_view(), name='driver-profile-api'),
    path('api/unavailable-dates/', views.DriverUnavailableDatesAPI.as_view(), name='driver-unavailable-dates'),
    path('api/customer/drivers/', views.CustomerDriverListAPI.as_view(), name='customer-driver-list'),
]
