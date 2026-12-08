
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Avg, Q
from django.utils import timezone

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from agent.models import AgentConversation
from bookings.models import Booking, BookingReview
from drivers.models import Driver, DriverUnavailableDate


# ==================================================
# SERIALIZERS
# ==================================================

def customer_display_name(user):
    return user.get_full_name() or user.username


def driver_display_name(driver):
    return driver.user.get_full_name() or driver.user.username


def serialize_driver_booking(booking):
    return {
        "id": booking.id,
        "customer_name": customer_display_name(booking.customer),
        "customer_email": booking.customer.email,
        "customer_phone": booking.customer_phone,
        "pickup_location_url": booking.pickup_location_url,
        "source": booking.source,
        "destination": booking.destination,
        "booking_date": str(booking.booking_date),
        "booking_time": booking.booking_time.strftime("%H:%M"),
        "distance_km": booking.distance_km,
        "fare": str(booking.fare),
        "status": booking.status,
        "expires_at": booking.expires_at.isoformat(),
        "created_at": booking.created_at.isoformat(),
    }


def serialize_customer_booking(booking):

    try:
        review = booking.review
        reviewed = True
        review_rating = review.rating
    except BookingReview.DoesNotExist:
        reviewed = False
        review_rating = None

    return {
        "id": booking.id,
        "driver_id": booking.driver.id,
        "driver_name": driver_display_name(booking.driver),
        "driver_email": booking.driver.user.email,

        # Driver contact number added for customer booking history.
        "driver_phone": booking.driver.phone,

        "car_model": booking.driver.car_model,
        "car_number": booking.driver.car_number,
        "source": booking.source,
        "destination": booking.destination,
        "booking_date": booking.booking_date.strftime("%Y-%m-%d"),
        "booking_time": booking.booking_time.strftime("%H:%M"),
        "distance_km": booking.distance_km,
        "fare": str(booking.fare),
        "status": booking.status,
        "expires_at": booking.expires_at.isoformat(),
        "created_at": booking.created_at.isoformat(),
        "reviewed": reviewed,
        "review_rating": review_rating,
    }


# ==================================================
# CUSTOMER: CONFIRM BOOKING
# ==================================================

class ConfirmBookingAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can create bookings"},
                status=status.HTTP_403_FORBIDDEN
            )

        if request.data.get("confirmed") is not True:
            return Response(
                {"error": "Customer confirmation is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        driver_id = request.data.get("driver_id")
        source = request.data.get("source")
        destination = request.data.get("destination")
        booking_date = request.data.get("booking_date")
        booking_time = request.data.get("booking_time")
        distance_km = request.data.get("distance_km")
        fare = request.data.get("fare")

        if not all([
            driver_id,
            source,
            destination,
            booking_date,
            booking_time,
            distance_km is not None,
            fare is not None
        ]):
            return Response(
                {"error": "Please provide all booking details"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            driver_id = int(driver_id)
            booking_date = date.fromisoformat(str(booking_date))
            booking_time = time.fromisoformat(str(booking_time))
            distance_km = Decimal(str(distance_km))
            fare = Decimal(str(fare))

            if (
                not distance_km.is_finite()
                or not fare.is_finite()
                or distance_km < 0
                or fare < 0
            ):
                raise ValueError

        except (ValueError, TypeError, InvalidOperation):
            return Response(
                {"error": "Invalid driver, date, time, distance or fare"},
                status=status.HTTP_400_BAD_REQUEST
            )

        now = timezone.now()
        today = timezone.localdate()

        if booking_date < today:
            return Response(
                {"error": "Cannot book a driver for a past date"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if booking_date == today and booking_time <= timezone.localtime().time():
            return Response(
                {"error": "Please select a future booking time"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get the latest AI agent conversation.
        conversation = (
            AgentConversation.objects
            .filter(user=request.user)
            .order_by("-id")
            .first()
        )

        agent_details = (
            conversation.booking_details or {}
        ) if conversation else {}

        customer_phone = agent_details.get("customer_phone") or ""
        pickup_location_url = agent_details.get("pickup_location_url") or ""

        if not customer_phone or not pickup_location_url:
            return Response(
                {
                    "error": (
                        "Customer phone number and pickup location are required. "
                        "Please complete the booking assistant steps again."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():

            # Lock driver to prevent simultaneous slot bookings.
            driver = (
                Driver.objects
                .select_for_update()
                .select_related("user")
                .filter(id=driver_id)
                .first()
            )

            if not driver:
                return Response(
                    {"error": "Driver not found"},
                    status=status.HTTP_404_NOT_FOUND
                )

            if not driver.is_available:
                return Response(
                    {"error": "Driver is currently unavailable"},
                    status=status.HTTP_409_CONFLICT
                )

            if DriverUnavailableDate.objects.filter(
                driver=driver,
                date=booking_date
            ).exists():
                return Response(
                    {"error": "Driver is unavailable on this date"},
                    status=status.HTTP_409_CONFLICT
                )

            has_booking = Booking.objects.filter(
                driver=driver,
                booking_date=booking_date,
                booking_time=booking_time
            ).filter(
                Q(status="accepted") |
                Q(status="pending", expires_at__gt=now)
            ).exists()

            if has_booking:
                return Response(
                    {"error": "This driver has already been booked for this time"},
                    status=status.HTTP_409_CONFLICT
                )

            booking = Booking.objects.create(
                customer=request.user,
                driver=driver,
                source=source,
                destination=destination,
                customer_phone=customer_phone,
                pickup_location_url=pickup_location_url,
                booking_date=booking_date,
                booking_time=booking_time,
                distance_km=float(distance_km),
                fare=fare,
                status="pending",
                expires_at=now + timedelta(hours=8),
            )

        return Response(
            {
                "message": "Booking request created successfully",
                "booking": {
                    "id": booking.id,
                    "driver": driver_display_name(driver),
                    "source": booking.source,
                    "destination": booking.destination,
                    "booking_date": str(booking.booking_date),
                    "booking_time": booking.booking_time.strftime("%H:%M"),
                    "distance_km": booking.distance_km,
                    "fare": str(booking.fare),
                    "status": booking.status,
                    "expires_at": booking.expires_at.isoformat(),
                }
            },
            status=status.HTTP_201_CREATED
        )


# ==================================================
# DRIVER: BOOKING REQUESTS
# ==================================================

class DriverBookingRequestsAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role != "driver":
            return Response(
                {"error": "Only drivers can view booking requests"},
                status=status.HTTP_403_FORBIDDEN
            )

        driver = Driver.objects.filter(user=request.user).first()

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        now = timezone.now()

        Booking.objects.filter(
            driver=driver,
            status="pending",
            expires_at__lte=now
        ).update(status="expired")

        all_bookings = (
            Booking.objects
            .filter(driver=driver)
            .select_related("customer")
            .order_by("-created_at")
        )

        pending_bookings = all_bookings.filter(
            status="pending",
            expires_at__gt=now
        )

        pending_count = pending_bookings.count()

        return Response({
            "total_bookings": all_bookings.count(),
            "pending_count": pending_count,
            "accepted_count": all_bookings.filter(status="accepted").count(),
            "completed_bookings": all_bookings.filter(status="completed").count(),
            "all_bookings": [
                serialize_driver_booking(item) for item in all_bookings
            ],
            "total_requests": pending_count,
            "requests": [
                serialize_driver_booking(item) for item in pending_bookings
            ],
        }, status=status.HTTP_200_OK)


# ==================================================
# DRIVER: ACCEPTED BOOKINGS
# ==================================================

class DriverAcceptedBookingsAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role != "driver":
            return Response(
                {"error": "Only drivers can view accepted bookings"},
                status=status.HTTP_403_FORBIDDEN
            )

        driver = Driver.objects.filter(user=request.user).first()

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        bookings = (
            Booking.objects
            .filter(driver=driver, status="accepted")
            .select_related("customer")
            .order_by("-created_at")
        )

        booking_list = [
            serialize_driver_booking(item) for item in bookings
        ]

        return Response({
            "total_accepted": len(booking_list),
            "bookings": booking_list,
        }, status=status.HTTP_200_OK)


# ==================================================
# DRIVER: ACCEPT / REJECT
# ==================================================

class DriverBookingResponseAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request, booking_id):

        if request.user.role != "driver":
            return Response(
                {"error": "Only drivers can respond to bookings"},
                status=status.HTTP_403_FORBIDDEN
            )

        action = request.data.get("action")

        if action not in ["accept", "reject"]:
            return Response(
                {"error": "Action must be accept or reject"},
                status=status.HTTP_400_BAD_REQUEST
            )

        driver = Driver.objects.filter(
            user=request.user
        ).select_related("user").first()

        if not driver:
            return Response(
                {"error": "Driver profile not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        with transaction.atomic():

            booking = (
                Booking.objects
                .select_for_update()
                .filter(id=booking_id, driver=driver)
                .select_related("customer")
                .first()
            )

            if not booking:
                return Response(
                    {"error": "Booking not found for this driver"},
                    status=status.HTTP_404_NOT_FOUND
                )

            if booking.status != "pending":
                return Response(
                    {"error": f"Booking is already {booking.status}"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if booking.expires_at <= timezone.now():
                booking.status = "expired"
                booking.save(update_fields=["status"])

                return Response(
                    {"error": "Booking has expired"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            driver_name = driver_display_name(driver)

            if action == "accept":
                booking.status = "accepted"
                title = "Booking Accepted"
                notification_type = "booking_accepted"
                message = (
                    f"Your booking from {booking.source} to {booking.destination} "
                    f"has been accepted by {driver_name}."
                )
            else:
                booking.status = "rejected"
                title = "Booking Rejected"
                notification_type = "booking_rejected"
                message = (
                    f"Your booking from {booking.source} to {booking.destination} "
                    f"has been rejected by {driver_name}."
                )

            booking.save(update_fields=["status"])

            from notifications.models import Notification

            Notification.objects.create(
                user=booking.customer,
                booking=booking,
                notification_type=notification_type,
                title=title,
                message=message,
            )

        past_tense = "accepted" if action == "accept" else "rejected"

        return Response({
            "message": f"Booking {past_tense} successfully",
            "booking_id": booking.id,
            "status": booking.status,
        }, status=status.HTTP_200_OK)


# ==================================================
# CUSTOMER: REVIEW
# ==================================================

class CustomerReviewAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can submit reviews"},
                status=status.HTTP_403_FORBIDDEN
            )

        booking_id = request.data.get("booking_id")
        raw_rating = request.data.get("rating")

        if booking_id is None or raw_rating is None:
            return Response(
                {"error": "Booking ID and rating are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if isinstance(raw_rating, bool):
            return Response(
                {"error": "Rating must be a whole number from 1 to 5"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            rating = int(str(raw_rating).strip())
            booking_id = int(booking_id)
        except (ValueError, TypeError):
            return Response(
                {"error": "Rating must be a whole number from 1 to 5"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if rating < 1 or rating > 5:
            return Response(
                {"error": "Rating must be a whole number from 1 to 5"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            with transaction.atomic():

                booking = (
                    Booking.objects
                    .select_for_update()
                    .select_related("driver")
                    .filter(
                        id=booking_id,
                        customer=request.user
                    )
                    .first()
                )

                if not booking:
                    return Response(
                        {"error": "Booking not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

                # Customer can review immediately after driver acceptance.
                if booking.status not in ["accepted", "completed"]:
                    return Response(
                        {
                            "error": (
                                "You can review only after the driver "
                                "accepts your booking"
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                if BookingReview.objects.filter(
                    booking=booking
                ).exists():
                    return Response(
                        {"error": "You have already reviewed this booking"},
                        status=status.HTTP_409_CONFLICT
                    )

                review = BookingReview.objects.create(
                    booking=booking,
                    rating=rating,
                )

                average_rating = (
                    BookingReview.objects
                    .filter(driver=booking.driver)
                    .aggregate(average=Avg("rating"))["average"]
                )

                booking.driver.rating = round(
                    float(average_rating or 0), 1
                )
                booking.driver.save(update_fields=["rating"])

        except IntegrityError:
            return Response(
                {"error": "You have already reviewed this booking"},
                status=status.HTTP_409_CONFLICT
            )

        return Response({
            "success": True,
            "message": "Thanks for your review!",
            "review": {
                "booking_id": booking.id,
                "rating": review.rating,
            },
            "driver_rating": booking.driver.rating,
        }, status=status.HTTP_201_CREATED)


# ==================================================
# CUSTOMER: BOOKING HISTORY
# ==================================================

class CustomerBookingHistoryAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can view booking history"},
                status=status.HTTP_403_FORBIDDEN
            )

        bookings = (
            Booking.objects
            .filter(customer=request.user)
            .select_related(
                "driver",
                "driver__user",
                "review"
            )
            .order_by("-created_at")
        )

        booking_list = [
            serialize_customer_booking(item) for item in bookings
        ]

        return Response({
            "total_bookings": len(booking_list),
            "bookings": booking_list,
        }, status=status.HTTP_200_OK)
