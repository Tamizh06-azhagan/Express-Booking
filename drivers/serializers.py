
from rest_framework import serializers
from .models import Driver


class DriverOnboardingSerializer(serializers.ModelSerializer):

    full_name = serializers.CharField(write_only=True)

    class Meta:
        model = Driver
        fields = [
            'full_name',
            'age',
            'phone',
            'experience',
            'car_model',
            'car_number',
            'car_description'
        ]

    def create(self, validated_data):

        full_name = validated_data.pop('full_name')

        name_parts = full_name.strip().split(maxsplit=1)

        user = self.context['request'].user
        user.first_name = name_parts[0]
        user.last_name = name_parts[1] if len(name_parts) > 1 else ''
        user.save()

        return Driver.objects.create(
            user=user,
            **validated_data
        )
