from django.db import models
from django.conf import settings


class Driver(models.Model):

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE
    )

    age = models.PositiveIntegerField()
    experience = models.PositiveIntegerField()
    rating = models.FloatField(default=0.0)
    phone = models.CharField(max_length=15)

    car_model = models.CharField(max_length=100)
    car_number = models.CharField(max_length=20)
    car_description = models.TextField(blank=True)

    is_available = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.user.username


class DriverUnavailableDate(models.Model):

    driver = models.ForeignKey(
        Driver,
        on_delete=models.CASCADE,
        related_name="unavailable_dates"
    )

    date = models.DateField()

    reason = models.CharField(
        max_length=255,
        blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["driver", "date"],
                name="unique_driver_unavailable_date"
            )
        ]
        ordering = ["date"]

    def __str__(self):
        return f"{self.driver.user.username} - {self.date}"
