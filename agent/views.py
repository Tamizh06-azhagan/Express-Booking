import hashlib
import json
import re
import time as time_module
from datetime import date, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlparse

import requests

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.db.models import Q

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework_simplejwt.authentication import JWTAuthentication

from drivers.models import Driver, DriverUnavailableDate
from bookings.models import Booking
from .models import AgentConversation


# ==================================================
# COMMON DRIVER AVAILABILITY
# ==================================================

def get_available_drivers(booking_date, booking_time, exclude_ids=None):

    exclude_ids = exclude_ids or []

    drivers = Driver.objects.filter(
        is_available=True
    ).exclude(
        id__in=exclude_ids
    ).select_related("user")

    now = timezone.now()
    available_drivers = []

    for driver in drivers:

        is_blocked = DriverUnavailableDate.objects.filter(
            driver=driver,
            date=booking_date
        ).exists()

        if is_blocked:
            continue

        has_booking = Booking.objects.filter(
            driver=driver,
            booking_date=booking_date,
            booking_time=booking_time
        ).filter(
            Q(status="accepted") |
            Q(status="pending", expires_at__gt=now)
        ).exists()

        if has_booking:
            continue

        available_drivers.append({
            "id": driver.id,
            "name": (
                driver.user.get_full_name()
                or driver.user.username
            ),
            "experience": driver.experience,
            "rating": driver.rating,
            "car_model": driver.car_model,
            "car_number": driver.car_number
        })

    available_drivers.sort(
        key=lambda item: (
            item["rating"],
            item["experience"]
        ),
        reverse=True
    )

    return available_drivers


# ==================================================
# PYTHON BOOKING DATE EXTRACTION
# ==================================================

def extract_booking_date(message, today):

    text = message.casefold()

    if "day after tomorrow" in text:
        return (today + timedelta(days=2)).isoformat()

    if "tomorrow" in text:
        return (today + timedelta(days=1)).isoformat()

    if "today" in text:
        return today.isoformat()

    match = re.search(
        r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b",
        text
    )

    if match:
        try:
            year, month, day = map(int, match.groups())
            return date(year, month, day).isoformat()
        except ValueError:
            return None

    match = re.search(
        r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b",
        text
    )

    if match:
        day, month, year = map(int, match.groups())

        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None

    return None


# ==================================================
# PYTHON BOOKING TIME EXTRACTION
# ==================================================

def extract_booking_time(message):

    text = message.casefold()

    match = re.search(
        r"\b(\d{1,2})(?::|\.)(\d{2})\s*(am|pm)?\b",
        text
    )

    if match:

        hour = int(match.group(1))
        minute = int(match.group(2))
        suffix = match.group(3)

    else:

        match = re.search(
            r"\b(\d{1,2})\s*(am|pm)\b",
            text
        )

        if not match:
            return None

        hour = int(match.group(1))
        minute = 0
        suffix = match.group(2)

    if hour < 0 or hour > 23 or minute > 59:
        return None

    if suffix == "pm" and hour < 12:
        hour += 12

    elif suffix == "am" and hour == 12:
        hour = 0

    elif not suffix:

        if any(word in text for word in [
            "afternoon",
            "evening",
            "night"
        ]) and 1 <= hour <= 11:
            hour += 12

        elif "morning" in text and hour == 12:
            hour = 0

    return f"{hour:02d}:{minute:02d}"


# ==================================================
# AI DATE AND TIME VALIDATION
# ==================================================

def validate_ai_date(value):

    if not isinstance(value, str):
        return None

    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        return None


def validate_ai_time(value):

    if not isinstance(value, str):
        return None

    try:
        return time.fromisoformat(value.strip()).strftime("%H:%M")
    except ValueError:
        return None


# ==================================================
# LOCATION CLEANING
# ==================================================

def clean_location(value):

    if not value or not isinstance(value, str):
        return None

    value = value.strip(" ,.!?")

    value = re.sub(
        r"\s+(driver|tomorrow|today|travel|booking|book|please).*$",
        "",
        value,
        flags=re.IGNORECASE
    )

    return value.strip(" ,.!?") or None


# ==================================================
# ROUTE EXTRACTION
# ==================================================

def remove_schedule_words(text):
    """
    Removes date and time phrases so they cannot be mistaken
    for part of a pickup or destination.
    """

    text = re.sub(
        r"\b(?:day after tomorrow|tomorrow|today)\b",
        " ",
        text,
        flags=re.IGNORECASE
    )

    text = re.sub(
        r"\b20\d{2}-\d{1,2}-\d{1,2}\b",
        " ",
        text
    )

    text = re.sub(
        r"\b\d{1,2}[/-]\d{1,2}[/-]20\d{2}\b",
        " ",
        text
    )

    text = re.sub(
        r"\b(?:at\s+)?\d{1,2}(?::|\.)\d{2}\s*(?:am|pm)?\b",
        " ",
        text,
        flags=re.IGNORECASE
    )

    text = re.sub(
        r"\b(?:at\s+)?\d{1,2}\s*(?:am|pm)\b",
        " ",
        text,
        flags=re.IGNORECASE
    )

    return re.sub(r"\s+", " ", text).strip()


def extract_route(message):

    # Stop words that mark the end of a location name.
    end_marker = (
        r"(?=\s+(?:driver|tomorrow|today|at|on|please|with)\b"
        r"|[,!?]|$)"
    )

    route_patterns = [
        rf"\bfrom\s+(.+?)\s+to\s+(.+?){end_marker}",
        rf"\b(.+?)\s+to\s+(.+?){end_marker}",
    ]

    # Split by commas so that date, time or driver text in other
    # segments cannot leak into the route.
    segments = [
        segment.strip()
        for segment in re.split(r"[,\n]", message)
        if segment.strip()
    ]

    route_segments = [
        segment for segment in segments
        if re.search(r"\b(from|to)\b", segment, flags=re.IGNORECASE)
    ]

    if not route_segments:
        route_segments = [message]

    for segment in route_segments:

        cleaned_segment = remove_schedule_words(segment)

        for pattern in route_patterns:

            match = re.search(
                pattern,
                cleaned_segment,
                flags=re.IGNORECASE
            )

            if match:

                source = clean_location(match.group(1))
                destination = clean_location(match.group(2))

                if source and destination:
                    return source, destination

    return None, None


# ==================================================
# CUSTOMER PHONE VALIDATION
# ==================================================

def validate_customer_phone(value):

    if not isinstance(value, str):
        return None

    phone = re.sub(
        r"[\s\-()]",
        "",
        value.strip()
    )

    if phone.startswith("+91"):
        phone = phone[3:]

    elif phone.startswith("91") and len(phone) == 12:
        phone = phone[2:]

    if re.fullmatch(r"[6-9]\d{9}", phone):
        return "+91" + phone

    return None


# ==================================================
# GOOGLE MAPS URL VALIDATION
# ==================================================

def validate_google_maps_url(value):

    if not isinstance(value, str):
        return None

    value = value.strip()

    try:

        parsed = urlparse(value)

        if parsed.scheme != "https":
            return None

        hostname = (parsed.hostname or "").lower()
        path = parsed.path.lower()

        if hostname == "maps.app.goo.gl":
            return value

        if hostname == "maps.google.com":
            return value

        if hostname == "goo.gl" and path.startswith("/maps"):
            return value

        if hostname in ["google.com", "www.google.com"]:
            if path.startswith("/maps"):
                return value

    except ValueError:
        return None

    return None


# ==================================================
# REGISTERED DRIVER MATCHING
# ==================================================

def find_registered_driver(message, ai_driver_name=None):

    drivers = Driver.objects.select_related("user").all()

    message_normalized = re.sub(
        r"[^a-z0-9]",
        "",
        message.casefold()
    )

    for driver in drivers:

        full_name = (
            driver.user.get_full_name()
            or driver.user.username
        )

        candidates = [
            full_name,
            driver.user.username
        ]

        for candidate in candidates:

            normalized = re.sub(
                r"[^a-z0-9]",
                "",
                candidate.casefold()
            )

            if normalized and normalized in message_normalized:
                return driver

    if ai_driver_name and isinstance(ai_driver_name, str):

        requested = re.sub(
            r"[^a-z0-9]",
            "",
            ai_driver_name.casefold()
        )

        for driver in drivers:

            full_name = (
                driver.user.get_full_name()
                or driver.user.username
            )

            candidates = [
                full_name,
                driver.user.username
            ]

            for candidate in candidates:

                normalized = re.sub(
                    r"[^a-z0-9]",
                    "",
                    candidate.casefold()
                )

                if requested and requested == normalized:
                    return driver

    return None


# ==================================================
# DRIVER AVAILABILITY API
# ==================================================

class DriverAvailabilityAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can check driver availability"},
                status=status.HTTP_403_FORBIDDEN
            )

        driver_id = request.data.get("driver_id")
        booking_date = request.data.get("booking_date")
        booking_time = request.data.get("booking_time")

        if not driver_id or not booking_date or not booking_time:
            return Response(
                {
                    "error": "driver_id, booking_date and booking_time are required"
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            driver_id = int(driver_id)
            booking_date = date.fromisoformat(booking_date)
            booking_time = time.fromisoformat(booking_time)

        except (ValueError, TypeError):
            return Response(
                {"error": "Invalid driver ID, date or time format"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if booking_date < timezone.localdate():
            return Response(
                {"error": "You cannot book a driver for a past date"},
                status=status.HTTP_400_BAD_REQUEST
            )

        driver = Driver.objects.filter(
            id=driver_id
        ).select_related("user").first()

        if not driver:
            return Response(
                {"error": "Driver not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        available_drivers = get_available_drivers(
            booking_date,
            booking_time
        )

        selected_driver = next(
            (
                item for item in available_drivers
                if item["id"] == driver.id
            ),
            None
        )

        if not selected_driver:
            return Response({
                "available": False,
                "reason": "Driver is unavailable for the requested date and time"
            })

        return Response({
            "available": True,
            "message": "Driver is available for this date and time",
            "driver": selected_driver,
            "booking_date": str(booking_date),
            "booking_time": booking_time.strftime("%H:%M")
        })


# ==================================================
# ALTERNATIVE DRIVER SUGGESTION API
# ==================================================

class SuggestDriversAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can request driver suggestions"},
                status=status.HTTP_403_FORBIDDEN
            )

        driver_id = request.data.get("driver_id")
        booking_date = request.data.get("booking_date")
        booking_time = request.data.get("booking_time")

        if not driver_id or not booking_date or not booking_time:
            return Response(
                {
                    "error": "driver_id, booking_date and booking_time are required"
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            driver_id = int(driver_id)
            booking_date = date.fromisoformat(booking_date)
            booking_time = time.fromisoformat(booking_time)

        except (ValueError, TypeError):
            return Response(
                {"error": "Invalid driver ID, date or time"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if booking_date < timezone.localdate():
            return Response(
                {"error": "Cannot search for drivers on a past date"},
                status=status.HTTP_400_BAD_REQUEST
            )

        requested_driver = Driver.objects.filter(
            id=driver_id
        ).select_related("user").first()

        if not requested_driver:
            return Response(
                {"error": "Requested driver not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        suggestions = get_available_drivers(
            booking_date,
            booking_time,
            exclude_ids=[driver_id]
        )

        return Response({
            "requested_driver": {
                "id": requested_driver.id,
                "name": (
                    requested_driver.user.get_full_name()
                    or requested_driver.user.username
                )
            },
            "booking_date": str(booking_date),
            "booking_time": booking_time.strftime("%H:%M"),
            "suggestions": suggestions,
            "message": (
                "Alternative drivers found"
                if suggestions
                else "No alternative drivers are available"
            )
        })


# ==================================================
# AI CHATBOT API WITH CONVERSATION MEMORY
# ==================================================

class AgentChatAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can use the booking assistant"},
                status=status.HTTP_403_FORBIDDEN
            )

        message = request.data.get("message", "")

        if not isinstance(message, str):
            return Response(
                {"error": "Message must be text"},
                status=status.HTTP_400_BAD_REQUEST
            )

        message = message.strip()

        if not message:
            return Response(
                {"error": "Please enter a message"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if len(message) > 2000:
            return Response(
                {"error": "Message is too long"},
                status=status.HTTP_400_BAD_REQUEST
            )

        today = timezone.localdate()

        conversation, created = AgentConversation.objects.get_or_create(
            user=request.user,
            defaults={
                "booking_details": {},
                "status": "collecting_details"
            }
        )

        saved_details = conversation.booking_details or {}
        booking_details = dict(saved_details)

        # ==================================================
        # RESET OLD CONVERSATION
        # ==================================================

        reset_messages = [
            "new booking",
            "start over",
            "reset booking",
            "cancel booking",
            "start new booking"
        ]

        if message.casefold() in reset_messages:

            conversation.booking_details = {}
            conversation.status = "collecting_details"
            conversation.save()

            return Response({
                "success": True,
                "intent": "booking",
                "status": "collecting_details",
                "booking_details": {},
                "reply": (
                    "Your previous booking conversation has been cleared. "
                    "Where would you like to travel?"
                )
            })

        # ==================================================
        # COLLECT CUSTOMER PHONE NUMBER
        # ==================================================

        if conversation.status == "collecting_customer_phone":

            customer_phone = validate_customer_phone(message)

            if not customer_phone:
                return Response({
                    "success": True,
                    "intent": "booking",
                    "status": "need_customer_phone",
                    "reply": (
                        "Please enter a valid 10-digit Indian mobile number."
                    )
                })

            booking_details["customer_phone"] = customer_phone

            conversation.booking_details = booking_details
            conversation.status = "collecting_pickup_location"
            conversation.save()

            return Response({
                "success": True,
                "intent": "booking",
                "status": "need_pickup_location",
                "booking_details": booking_details,
                "reply": (
                    "Thank you! Now please share your exact pickup "
                    "location using a Google Maps link."
                )
            })

        # ==================================================
        # COLLECT GOOGLE MAPS PICKUP LOCATION
        # ==================================================

        if conversation.status == "collecting_pickup_location":

            pickup_location_url = validate_google_maps_url(message)

            if not pickup_location_url:
                return Response({
                    "success": True,
                    "intent": "booking",
                    "status": "need_pickup_location",
                    "reply": (
                        "Please share a valid Google Maps location link. "
                        "Open Google Maps, select your pickup location, "
                        "tap Share, and send the link here."
                    )
                })

            booking_details["pickup_location_url"] = pickup_location_url

            conversation.booking_details = booking_details
            conversation.status = "awaiting_booking_confirmation"
            conversation.save()

            return Response({
                "success": True,
                "intent": "booking",
                "status": "awaiting_booking_confirmation",
                "booking_details": booking_details,
                "reply": (
                    "Your phone number and pickup location have been saved. "
                    "Your selected driver is available. "
                    "Would you like to proceed with the route preview? "
                    "Please reply Yes or No."
                )
            })

        # ==================================================
        # HANDLE CUSTOMER BOOKING CONFIRMATION
        # ==================================================

        if conversation.status == "awaiting_booking_confirmation":

            if not booking_details.get("customer_phone"):

                conversation.status = "collecting_customer_phone"
                conversation.save()

                return Response({
                    "success": True,
                    "status": "need_customer_phone",
                    "reply": "Please enter your mobile number first."
                })

            if not booking_details.get("pickup_location_url"):

                conversation.status = "collecting_pickup_location"
                conversation.save()

                return Response({
                    "success": True,
                    "status": "need_pickup_location",
                    "reply": (
                        "Please share your Google Maps pickup location first."
                    )
                })

            normalized_message = re.sub(
                r"\s+",
                " ",
                re.sub(
                    r"[^a-z0-9 ]",
                    " ",
                    message.casefold()
                )
            ).strip()

            positive_messages = {
                "yes",
                "yes please",
                "okay",
                "ok",
                "sure",
                "confirm",
                "confirmed",
                "go ahead",
                "lets book",
                "let us book",
                "proceed",
                "sounds good",
                "book it"
            }

            negative_messages = {
                "no",
                "no thanks",
                "not now",
                "cancel",
                "dont book",
                "do not book"
            }

            if normalized_message in positive_messages:

                try:
                    booking_date = date.fromisoformat(
                        booking_details["booking_date"]
                    )

                    booking_time = time.fromisoformat(
                        booking_details["booking_time"]
                    )

                    driver_id = int(booking_details["driver_id"])

                except (ValueError, TypeError, KeyError):
                    return Response({
                        "success": False,
                        "status": "invalid_booking_details",
                        "reply": (
                            "Sorry! Booking details are incomplete. "
                            "Please start a new booking."
                        )
                    })

                if booking_date < timezone.localdate():

                    conversation.booking_details = {}
                    conversation.status = "collecting_details"
                    conversation.save()

                    return Response({
                        "success": False,
                        "status": "need_details",
                        "reply": (
                            "Your selected travel date has passed. "
                            "Please provide a new travel date."
                        )
                    })

                available_drivers = get_available_drivers(
                    booking_date,
                    booking_time
                )

                selected_driver = next(
                    (
                        item for item in available_drivers
                        if item["id"] == driver_id
                    ),
                    None
                )

                if not selected_driver:

                    suggestions = get_available_drivers(
                        booking_date,
                        booking_time,
                        exclude_ids=[driver_id]
                    )

                    conversation.status = "awaiting_driver_selection"
                    conversation.save()

                    return Response({
                        "success": True,
                        "intent": "booking",
                        "status": "alternatives_available",
                        "booking_details": booking_details,
                        "suggestions": suggestions,
                        "reply": (
                            "Sorry! This driver is no longer available. "
                            "Please select another available driver."
                        )
                    })

                return Response({
                    "success": True,
                    "intent": "booking",
                    "status": "route_preview_ready",
                    "booking_details": booking_details,
                    "driver": selected_driver,
                    "reply": (
                        "Excellent! Your driver is available. "
                        "Let me prepare your trip details, route "
                        "and estimated fare."
                    )
                })

            if normalized_message in negative_messages:

                conversation.booking_details = {}
                conversation.status = "collecting_details"
                conversation.save()

                return Response({
                    "success": True,
                    "intent": "booking",
                    "status": "booking_cancelled",
                    "booking_details": {},
                    "reply": (
                        "No problem! Your booking request has not "
                        "been created. You can start a new booking "
                        "whenever you are ready."
                    )
                })

        # ==================================================
        # PYTHON EXTRACTION
        # ==================================================

        new_date = extract_booking_date(message, today)
        new_time = extract_booking_time(message)

        new_source, new_destination = extract_route(message)

        # ==================================================
        # OLLAMA EXTRACTION
        # ==================================================

        extracted = {}
        ai_driver_name = None

        prompt = f"""
You are Express Booking, a professional car booking assistant.

Today's date is {today}.

Understand the customer's message in English.

Extract booking information from the customer message.

Return ONLY valid JSON in this format:

{{
    "intent": "booking",
    "driver_name": null,
    "booking_date": null,
    "booking_time": null,
    "source": null,
    "destination": null
}}

Rules:

- Tomorrow means tomorrow.
- Day after tomorrow means two days from today.
- Today means today.
- Afternoon 2:30 means 14:30.
- Evening 6 means 18:00.
- Chennai to Madurai means source Chennai and destination Madurai.
- Extract driver name when mentioned.
- Date format must be YYYY-MM-DD.
- Time format must be HH:MM.
- Use null for missing information.
- Never invent booking details.
- Return JSON only. Do not add explanations.

Customer message:
{message}
"""

        try:

            ollama_url = (
                settings.OLLAMA_BASE_URL.rstrip("/")
                + "/api/generate"
            )

            response = requests.post(
                ollama_url,
                json={
                    "model": settings.OLLAMA_MODEL,
                    "prompt": prompt,
                    "stream": False,
                    "format": "json",
                    "options": {
                        "temperature": 0
                    }
                },
                timeout=90
            )

            response.raise_for_status()

            ai_text = response.json().get("response", "")
            extracted = json.loads(ai_text)

            if not isinstance(extracted, dict):
                extracted = {}

            ai_driver_name = extracted.get("driver_name")

        except (
            requests.exceptions.RequestException,
            ValueError,
            TypeError,
            AttributeError
        ):
            extracted = {}

        # ==================================================
        # MERGE NEW DETAILS WITH SAVED DETAILS
        # ==================================================

        ai_date = validate_ai_date(
            extracted.get("booking_date")
        )

        ai_time = validate_ai_time(
            extracted.get("booking_time")
        )

        new_values = {
            "booking_date": new_date or ai_date,
            "booking_time": new_time or ai_time,
            "source": new_source or extracted.get("source"),
            "destination": (
                new_destination or extracted.get("destination")
            )
        }

        for key, value in new_values.items():

            if isinstance(value, str) and value.strip():
                booking_details[key] = value.strip()

        if booking_details.get("source"):
            booking_details["source"] = clean_location(
                booking_details["source"]
            )

        if booking_details.get("destination"):
            booking_details["destination"] = clean_location(
                booking_details["destination"]
            )

        # ==================================================
        # FIND REGISTERED DRIVER
        # ==================================================

        current_driver = find_registered_driver(
            message,
            ai_driver_name
        )

        if current_driver:

            booking_details["driver_id"] = current_driver.id

            booking_details["driver_name"] = (
                current_driver.user.get_full_name()
                or current_driver.user.username
            )

            if conversation.status == "awaiting_driver_selection":

                for field in [
                    "source",
                    "destination",
                    "booking_date",
                    "booking_time"
                ]:

                    if saved_details.get(field):
                        booking_details[field] = saved_details[field]

        elif ai_driver_name and isinstance(ai_driver_name, str):

            booking_details["driver_name"] = ai_driver_name.strip()
            booking_details.pop("driver_id", None)

        # ==================================================
        # DETECT BOOKING INTENT
        # ==================================================

        booking_keywords = [
            "book",
            "booking",
            "driver",
            "car",
            "travel",
            "ride"
        ]

        active_statuses = [
            "collecting_details",
            "awaiting_driver_selection",
            "awaiting_booking_confirmation"
        ]

        active_conversation = (
            bool(saved_details)
            and conversation.status in active_statuses
        )

        looks_like_booking = (
            active_conversation
            or any(
                word in message.casefold()
                for word in booking_keywords
            )
            or bool(
                new_date
                and new_time
                and new_source
                and new_destination
            )
        )

        if not looks_like_booking:

            return Response({
                "success": True,
                "intent": "other",
                "reply": (
                    "Hi! I am Express Booking. "
                    "I can help you find and book a driver. "
                    "Tell me your travel date, time and route."
                )
            })

        # ==================================================
        # REQUIRED DETAILS
        # ==================================================

        required_fields = [
            "booking_date",
            "booking_time",
            "source",
            "destination"
        ]

        missing_fields = [
            field for field in required_fields
            if not booking_details.get(field)
        ]

        if missing_fields:

            conversation.booking_details = booking_details
            conversation.status = "collecting_details"
            conversation.save()

            questions = {
                "booking_date": "What date would you like to travel?",
                "booking_time": "What time would you like to travel?",
                "source": "Where should your journey start?",
                "destination": "Where would you like to go?"
            }

            return Response({
                "success": True,
                "intent": "booking",
                "status": "need_details",
                "booking_details": booking_details,
                "missing_fields": missing_fields,
                "reply": questions[missing_fields[0]]
            })

        # ==================================================
        # VALIDATE DATE AND TIME
        # ==================================================

        try:

            booking_date = date.fromisoformat(
                booking_details["booking_date"]
            )

            booking_time = time.fromisoformat(
                booking_details["booking_time"]
            )

        except (ValueError, TypeError):

            conversation.booking_details = {}
            conversation.status = "collecting_details"
            conversation.save()

            return Response({
                "success": False,
                "error": "Invalid date or time. Please provide them again."
            }, status=status.HTTP_400_BAD_REQUEST)

        if booking_date < today:

            booking_details.pop("booking_date", None)

            conversation.booking_details = booking_details
            conversation.status = "collecting_details"
            conversation.save()

            return Response({
                "success": False,
                "status": "need_details",
                "error": (
                    "You cannot book for a past date. "
                    "Please provide a future date."
                )
            }, status=status.HTTP_400_BAD_REQUEST)

        # ==================================================
        # FIND REQUESTED DRIVER
        # ==================================================

        requested_driver = None
        driver_id = booking_details.get("driver_id")

        if driver_id:

            requested_driver = Driver.objects.filter(
                id=driver_id
            ).select_related("user").first()

        # ==================================================
        # CHECK DRIVER AVAILABILITY
        # ==================================================

        available_drivers = get_available_drivers(
            booking_date,
            booking_time
        )

        if requested_driver:

            selected_driver = next(
                (
                    driver for driver in available_drivers
                    if driver["id"] == requested_driver.id
                ),
                None
            )

            if selected_driver:

                conversation.booking_details = booking_details
                conversation.status = "collecting_customer_phone"
                conversation.save()

                return Response({
                    "success": True,
                    "intent": "booking",
                    "status": "need_customer_phone",

                    "booking_details": {
                        "driver_id": requested_driver.id,
                        "driver_name": selected_driver["name"],
                        "booking_date": str(booking_date),
                        "booking_time": booking_time.strftime("%H:%M"),
                        "source": booking_details["source"],
                        "destination": booking_details["destination"]
                    },

                    "driver": selected_driver,

                    "reply": (
                        f"Good news! {selected_driver['name']} "
                        "is available. Before proceeding, "
                        "please enter your 10-digit mobile number."
                    )
                })

            unavailable_message = (
                f"Sorry! {booking_details.get('driver_name')} "
                "is registered, but is not available "
                "at your requested date and time."
            )

        else:

            requested_name = booking_details.get("driver_name")

            if requested_name:

                unavailable_message = (
                    f"Sorry! No registered driver named "
                    f"{requested_name} was found."
                )

            else:

                unavailable_message = (
                    "Please select one of our available drivers."
                )

        # ==================================================
        # ALTERNATIVE DRIVER SUGGESTIONS
        # ==================================================

        conversation.booking_details = booking_details
        conversation.status = "awaiting_driver_selection"
        conversation.save()

        if available_drivers:

            return Response({
                "success": True,
                "intent": "booking",
                "status": "alternatives_available",

                "booking_details": {
                    "booking_date": str(booking_date),
                    "booking_time": booking_time.strftime("%H:%M"),
                    "source": booking_details["source"],
                    "destination": booking_details["destination"]
                },

                "requested_driver": booking_details.get("driver_name"),
                "suggestions": available_drivers,

                "reply": (
                    unavailable_message
                    + " Here are the available drivers. "
                    "Please select one."
                )
            })

        return Response({
            "success": True,
            "intent": "booking",
            "status": "no_drivers_available",
            "booking_details": booking_details,
            "suggestions": [],
            "reply": (
                unavailable_message
                + " No alternative drivers are available "
                "for this date and time."
            )
        })


# ==================================================
# LOCATION GEOCODING
# ==================================================

def geocode_location(location):

    normalized_location = location.strip().lower()

    # Hash the key so spaces and long names are cache-safe.
    cache_key = "express_booking_geo_" + hashlib.md5(
        normalized_location.encode("utf-8")
    ).hexdigest()

    cached_result = cache.get(cache_key)

    if cached_result:
        return cached_result

    url = "https://nominatim.openstreetmap.org/search"

    headers = {
        "User-Agent": "ExpressBooking/1.0"
    }

    params = {
        "q": location,
        "format": "json",
        "limit": 1
    }

    try:

        response = requests.get(
            url,
            params=params,
            headers=headers,
            timeout=15
        )

        response.raise_for_status()

        results = response.json()

        if not results:
            return None

        coordinates = {
            "latitude": float(results[0]["lat"]),
            "longitude": float(results[0]["lon"])
        }

        cache.set(
            cache_key,
            coordinates,
            60 * 60 * 24 * 30
        )

        return coordinates

    except (
        requests.exceptions.RequestException,
        ValueError,
        KeyError,
        TypeError
    ):
        return None


# ==================================================
# ROUTE PREVIEW API
# ==================================================

class RoutePreviewAPI(APIView):

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):

        if request.user.role != "customer":
            return Response(
                {"error": "Only customers can preview a route"},
                status=status.HTTP_403_FORBIDDEN
            )

        conversation = AgentConversation.objects.filter(
            user=request.user
        ).first()

        if not conversation:
            return Response(
                {"error": "No active booking conversation found"},
                status=status.HTTP_404_NOT_FOUND
            )

        if conversation.status != "awaiting_booking_confirmation":
            return Response(
                {"error": "Please complete driver confirmation first"},
                status=status.HTTP_400_BAD_REQUEST
            )

        booking_details = conversation.booking_details or {}

        required_fields = [
            "driver_id",
            "source",
            "destination",
            "booking_date",
            "booking_time",
            "customer_phone",
            "pickup_location_url"
        ]

        missing_fields = [
            field for field in required_fields
            if not booking_details.get(field)
        ]

        if missing_fields:
            return Response(
                {
                    "error": "Booking details are incomplete",
                    "missing_fields": missing_fields
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        valid_phone = validate_customer_phone(
            booking_details.get("customer_phone")
        )

        valid_pickup_url = validate_google_maps_url(
            booking_details.get("pickup_location_url")
        )

        if not valid_phone or not valid_pickup_url:
            return Response(
                {"error": "Invalid customer phone number or pickup location"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:

            booking_date = date.fromisoformat(
                booking_details["booking_date"]
            )

            booking_time = time.fromisoformat(
                booking_details["booking_time"]
            )

            driver_id = int(booking_details["driver_id"])

        except (ValueError, TypeError, KeyError):

            return Response(
                {"error": "Invalid booking details"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if booking_date < timezone.localdate():
            return Response(
                {"error": "Travel date has already passed"},
                status=status.HTTP_400_BAD_REQUEST
            )

        available_drivers = get_available_drivers(
            booking_date,
            booking_time
        )

        selected_driver = next(
            (
                driver for driver in available_drivers
                if driver["id"] == driver_id
            ),
            None
        )

        if not selected_driver:
            return Response(
                {
                    "success": False,
                    "status": "driver_unavailable",
                    "error": (
                        "Sorry! This driver is no longer available. "
                        "Please start a new booking or select another driver."
                    )
                },
                status=status.HTTP_409_CONFLICT
            )

        source = booking_details["source"]
        destination = booking_details["destination"]

        source_coordinates = geocode_location(source)

        if not source_coordinates:
            return Response(
                {"error": f"Could not locate starting place: {source}"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Nominatim usage policy: keep requests spaced out.
        time_module.sleep(1)

        destination_coordinates = geocode_location(destination)

        if not destination_coordinates:
            return Response(
                {"error": f"Could not locate destination: {destination}"},
                status=status.HTTP_400_BAD_REQUEST
            )

        source_lon = source_coordinates["longitude"]
        source_lat = source_coordinates["latitude"]

        destination_lon = destination_coordinates["longitude"]
        destination_lat = destination_coordinates["latitude"]

        osrm_url = (
            "https://router.project-osrm.org/route/v1/driving/"
            f"{source_lon},{source_lat};"
            f"{destination_lon},{destination_lat}"
        )

        try:

            route_response = requests.get(
                osrm_url,
                params={
                    "overview": "full",
                    "geometries": "geojson"
                },
                timeout=30
            )

            route_response.raise_for_status()
            route_data = route_response.json()

        except requests.exceptions.RequestException:

            return Response(
                {
                    "error": (
                        "Unable to calculate the route right now. "
                        "Please try again."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE
            )

        if (
            route_data.get("code") != "Ok"
            or not route_data.get("routes")
        ):
            return Response(
                {"error": "No driving route found between these locations"},
                status=status.HTTP_400_BAD_REQUEST
            )

        route = route_data["routes"][0]

        distance_km = round(
            route["distance"] / 1000,
            2
        )

        duration_minutes = round(
            route["duration"] / 60
        )

        # Fare calculation: ₹15 per kilometre
        fare = (
            Decimal(str(distance_km)) * Decimal("15")
        ).quantize(
            Decimal("1"),
            rounding=ROUND_HALF_UP
        )

        return Response({
            "success": True,
            "status": "route_preview_ready",

            "booking_details": {
                "driver_id": driver_id,
                "driver_name": selected_driver["name"],
                "source": source,
                "destination": destination,
                "booking_date": str(booking_date),
                "booking_time": booking_time.strftime("%H:%M"),
                "customer_phone": valid_phone,
                "pickup_location_url": valid_pickup_url
            },

            "driver": selected_driver,

            "route": {
                "distance_km": distance_km,
                "duration_minutes": duration_minutes,
                "geometry": route["geometry"]["coordinates"],
                "source_coordinates": [
                    source_lat,
                    source_lon
                ],
                "destination_coordinates": [
                    destination_lat,
                    destination_lon
                ]
            },

            "fare": {
                "rate_per_km": 15,
                "estimated_fare": float(fare),
                "currency": "INR"
            },

            "reply": (
                "Your route is ready! Please review your trip "
                "details and estimated fare before confirming."
            )
        })