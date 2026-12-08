
from datetime import date

from django.shortcuts import render
from django.utils import timezone

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import Driver, DriverUnavailableDate
from .serializers import DriverOnboardingSerializer

from bookings.models import BookingReview


# Driver onboarding page
def driver_onboarding(request):
    return render(request, 'driver_onboarding.html')


# Driver Dashboard page
def driver_dashboard(request):
    return render(request, 'driver_dashboard.html')


# Accepted bookings page
def accepted_bookings(request):
    return render(request, 'accepted_bookings.html')


# Driver onboarding API
class DriverOnboardingAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != 'driver':
            return Response(
                {"error": "Only drivers can complete onboarding"},
                status=status.HTTP_403_FORBIDDEN
            )

        if Driver.objects.filter(user=request.user).exists():
            return Response(
                {"error": "Driver profile already exists"},
                status=status.HTTP_409_CONFLICT
            )

        serializer = DriverOnboardingSerializer(
            data=request.data,
            context={'request': request}
        )

        if serializer.is_valid():
            serializer.save()
            return Response(
                {"message": "Driver profile created successfully"},
                status=status.HTTP_201_CREATED
            )

        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )


# Driver Profile API
class DriverProfileAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role != 'driver':
            return Response(
                {"error": "Only drivers can access this profile"},
                status=status.HTTP_403_FORBIDDEN
            )

        driver = Driver.objects.filter(user=request.user).first()

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        return Response({
            "full_name": request.user.get_full_name(),
            "email": request.user.email,
            "phone": driver.phone,
            "age": driver.age,
            "experience": driver.experience,
            "rating": driver.rating,
            "car_model": driver.car_model,
            "car_number": driver.car_number,
            "car_description": driver.car_description,
            "is_available": driver.is_available
        })


# Driver Availability Calendar API
class DriverUnavailableDatesAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get_driver(self, request):

        if request.user.role != "driver":
            return None

        return Driver.objects.filter(
            user=request.user
        ).first()

    def get(self, request):

        driver = self.get_driver(request)

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        unavailable_dates = DriverUnavailableDate.objects.filter(
            driver=driver
        ).values("id", "date", "reason")

        return Response(list(unavailable_dates))

    def post(self, request):

        driver = self.get_driver(request)

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        selected_date = request.data.get("date")
        reason = request.data.get("reason", "")

        try:
            selected_date = date.fromisoformat(selected_date)

        except (ValueError, TypeError):
            return Response(
                {"error": "Please provide a valid date (YYYY-MM-DD)"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if selected_date < timezone.localdate():
            return Response(
                {"error": "You cannot mark a past date unavailable"},
                status=status.HTTP_400_BAD_REQUEST
            )

        unavailable, created = DriverUnavailableDate.objects.get_or_create(
            driver=driver,
            date=selected_date,
            defaults={"reason": reason}
        )

        if not created:
            return Response(
                {"error": "This date is already marked unavailable"},
                status=status.HTTP_409_CONFLICT
            )

        return Response(
            {
                "message": "Date marked unavailable successfully",
                "date": str(unavailable.date)
            },
            status=status.HTTP_201_CREATED
        )

    def delete(self, request):

        driver = self.get_driver(request)

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        selected_date = request.data.get("date")

        try:
            selected_date = date.fromisoformat(selected_date)

        except (ValueError, TypeError):
            return Response(
                {"error": "Please provide a valid date (YYYY-MM-DD)"},
                status=status.HTTP_400_BAD_REQUEST
            )

        deleted_count, _ = DriverUnavailableDate.objects.filter(
            driver=driver,
            date=selected_date
        ).delete()

        if not deleted_count:
            return Response(
                {"error": "Unavailable date not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        return Response(
            {"message": "Date is now available"},
            status=status.HTTP_200_OK
        )


# Customer Driver List API
class CustomerDriverListAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can view drivers"},
                status=status.HTTP_403_FORBIDDEN
            )

        drivers = Driver.objects.filter(
            is_available=True
        ).select_related(
            "user"
        ).order_by(
            "-rating",
            "-experience"
        )

        driver_list = []

        for driver in drivers:

            review_count = BookingReview.objects.filter(
                driver=driver
            ).count()

            driver_list.append({
                "id": driver.id,
                "name": (
                    driver.user.get_full_name()
                    or driver.user.username
                ),
                "phone": driver.phone,
                "experience": driver.experience,
                "rating": round(driver.rating, 1),
                "review_count": review_count,
                "car_model": driver.car_model,
                "car_number": driver.car_number,
                "car_description": driver.car_description
            })

        return Response({
            "total_drivers": len(driver_list),
            "drivers": driver_list
        }, status=status.HTTP_200_OK)
